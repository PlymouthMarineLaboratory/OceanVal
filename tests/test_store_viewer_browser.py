"""View the observational datastore in a browser: the landing page's tile, the page with the two tiles, and the pages of the
gridded and of the point data the store holds (MatchupMaps and matchupPoints in oceanval_app.html, as the pages of an existing
validation's matchups are). Skipped where Chromium is not installed. tests/test_store_viewer.py checks the values and
tests/test_store_expand.py the Expand form."""

import json
import os
import re
import threading

import numpy as np
import pandas as pd
import pytest
import store_files as made
from test_app import leftover_dir  # noqa: F401 (autouse)
from test_matchup_viewer_browser import _maps, _over, _read, _save_window, _settled, _show_area, _toast
from test_store_expand import finish, started  # noqa: F401

from oceanval import data_store
from oceanval.app import App

MAP_READY = "() => window.OceanValMap && OceanValMap.state().ready"


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    folder = tmp_path_factory.mktemp("store")
    made.fill(folder)
    return folder


def _window(browser, folder, tmp_path):
    """(the page, the app, the errors the page has had) on the page of the data store, once it has been looked at."""
    with open(os.environ["OCEANVALRC"], "w") as file:
        json.dump({"settings": {"data_store": str(folder)}}, file)
    app = App(cwd=str(tmp_path))
    app.leftovers_asked = True
    url = app.start()
    tab = browser.new_page(viewport={"width": 1400, "height": 900})
    tab.set_default_timeout(20000)
    problems = []
    tab.on("pageerror", lambda error: problems.append(str(error)))
    tab.on("console", lambda said: problems.append(said.text) if said.type == "error" else None)
    tab.goto(url)
    tab.click("#home-datastore")
    tab.wait_for_selector("#store-gridded:not([disabled])")
    return tab, app, problems


@pytest.fixture
def page(browser, store, tmp_path):
    tab, app, problems = _window(browser, store, tmp_path)
    try:
        yield tab, app
        assert problems == []
    finally:
        tab.close()
        app.close()


def _gridded(tab, variable, recipe):
    if tab.is_visible("#store-gridded"):
        tab.click("#store-gridded")
    tab.wait_for_function("() => document.getElementById('mg-variable').options.length > 0")
    _settled(tab)
    tab.select_option("#mg-variable", variable)
    tab.select_option("#mg-source", recipe)
    _settled(tab)


def _points(tab, variable, recipe):
    if tab.is_visible("#store-point"):
        tab.click("#store-point")
    tab.wait_for_function("() => document.getElementById('mp-variable').options.length > 0")
    tab.select_option("#mp-variable", variable)
    tab.select_option("#mp-source", recipe)
    tab.wait_for_function(MAP_READY)


def _groups(tab, id_):
    """The groups of a list and what is in each."""
    return tab.evaluate("(id) => [...document.getElementById(id).children].map((g) => [g.label, [...g.children].map((o) => o.value)])", id_)


# ---- the way there ----

def test_the_tile_the_two_tiles_and_the_way_back(page):
    tab, app = page
    assert tab.text_content("#title") == ""
    assert tab.locator("#view-datastore .choice__title").all_text_contents() == ["Gridded data", "Point data"]
    assert tab.inner_text("#store-gridded .choice__text").startswith("1 complete, 3 partial, ")
    assert tab.inner_text("#store-point .choice__text").startswith("2 complete, 2 partial, ")
    for kind in ("gridded", "point"):
        assert re.fullmatch(r"[\d.]+ (bytes|KB|MB|GB) downloaded", tab.inner_text(f"#store-{kind} .choice__text").split("\n")[1])
    assert tab.inner_text("#store-where") == ""
    for tile, view, shown in (("#store-gridded", "store_maps", "#view-matchup-maps"), ("#store-point", "store_points", "#view-matchup-points")):
        tab.click(tile)
        tab.wait_for_selector(f"{shown}:not([hidden])")
        assert app.view == view
        tab.click("#back-open")
        tab.wait_for_selector("#view-datastore:not([hidden])")
        tab.wait_for_selector("#store-gridded:not([disabled])")
    tab.click("#back-open")
    tab.wait_for_selector("#view-home:not([hidden])")


def test_what_is_held_is_first_in_the_lists(page):
    tab, _ = page
    tab.click("#store-gridded")
    tab.wait_for_function("() => document.getElementById('mg-variable').options.length > 0")
    _settled(tab)
    held, rest = _groups(tab, "mg-variable")
    assert held[0] == "In the data store" and set(held[1]) == {"nitrate", "temperature"}
    assert rest[0] == "Not downloaded" and "phosphate" in rest[1]
    # something that is held is what is on show
    assert tab.input_value("#mg-variable") in held[1]
    tab.select_option("#mg-variable", "temperature")
    held, rest = _groups(tab, "mg-source")
    assert set(held[1]) == {"cobe2", "woa23"} and "ostia" in rest[1] and tab.input_value("#mg-source") in held[1]
    tab.click("#back-open")
    tab.click("#store-point")
    tab.wait_for_function("() => document.getElementById('mp-variable').options.length > 0")
    held, _ = _groups(tab, "mp-variable")
    assert set(held[1]) == {"nitrate", "temperature", "salinity", "macrobenthos"}


# ---- the gridded data ----

def test_the_map_stays_in_place_as_the_area_changes(page):
    tab, _ = page
    _gridded(tab, "temperature", "cobe2")
    said = tab.inner_text("#mg-held")
    assert "Partial" in said and "2000–2002" in said and "2001: lon 0.5 to 19.5, lat 50.5 to 64.5" in said
    first = _maps(tab)["observation"]
    assert first["range"] == [-180, 180, -90, 90]
    assert tab.inner_text("#mg-when") == "January 2000" and "January 2000 is held for lon -9.5 to 4.5" in tab.inner_text("#view-matchup-maps")
    # a year on, whose area is another
    tab.evaluate("() => { const s = document.getElementById('mg-step'); s.value = 12; s.dispatchEvent(new Event('input', { bubbles: true })); s.dispatchEvent(new Event('change', { bubbles: true })); }")
    tab.wait_for_function("() => document.getElementById('mg-when').textContent === 'January 2001'")
    tab.wait_for_timeout(300)
    _settled(tab)
    then = _maps(tab)["observation"]
    assert then["range"] == first["range"] and then["clim"] == first["clim"] and then["frame"] == first["frame"]
    assert "January 2001 is held for lon 0.5 to 19.5" in tab.inner_text("#view-matchup-maps")
    # there is one map, of the observations
    assert list(_maps(tab)) == ["observation"]


def test_a_click_plots_every_year_that_has_the_place(page):
    tab, _ = page
    _gridded(tab, "temperature", "cobe2")
    tab.mouse.click(*_over(tab, "observation", 100, 0))
    tab.wait_for_function("() => document.body.textContent.includes('There is no data there.')")
    # (two clicks at once are a double click, wherever they are)
    tab.wait_for_timeout(500)
    tab.mouse.click(*_over(tab, "observation", 2.5, 52.5))
    tab.wait_for_selector("#spot-dialog:not([hidden])")
    assert tab.locator("#spot-choices .choice__title").all_text_contents() == ["Time series", "Seasonal cycle"]
    tab.click("#spot-choices [data-kind=series]")
    _read(tab)
    assert tab.is_hidden("#spot-error") and "Temperature" in tab.inner_text("#spot-title")
    tab.keyboard.press("Escape")
    tab.wait_for_selector("#spot-dialog", state="hidden")


def _area_read(tab, id_="mg-held"):
    tab.wait_for_function("(id) => !document.getElementById(id).textContent.includes('Reading the area')", arg=id_)
    return tab.inner_text(f"#{id_}")


def test_the_area_comes_after_the_rest_and_only_on_its_own_dataset(page, monkeypatch):
    """Its files are read for it, which can take a while: the lists and the map do not wait for it."""
    tab, app = page
    let_go, really = threading.Event(), app.view_data_store_area

    def slow(name, recipe):
        if recipe == "cobe2":
            let_go.wait(20)
        return really(name, recipe)

    monkeypatch.setattr(app, "view_data_store_area", slow)
    try:
        _gridded(tab, "temperature", "cobe2")
        said = tab.inner_text("#mg-held")
        assert "Held: 2000–2002; surface only." in said and "Reading the area" in said and _maps(tab)
        # another dataset has its own, whatever that of the first is doing
        tab.select_option("#mg-variable", "nitrate")
        tab.select_option("#mg-source", "nsbc")
        _settled(tab)
        own = _area_read(tab)
        assert "Complete" in own and "lat 48.5" in own
        let_go.set()
        tab.wait_for_timeout(500)
        assert tab.inner_text("#mg-held") == own
    finally:
        let_go.set()
    _gridded(tab, "temperature", "cobe2")
    said = _area_read(tab)
    assert tab.locator("#mg-held li").count() == 3 and "2001: lon 0.5 to 19.5, lat 50.5 to 64.5" in said


def test_an_area_that_cannot_be_read_is_said_so(page, monkeypatch):
    tab, app = page
    really = app.view_data_store_area
    monkeypatch.setattr(app, "view_data_store_area", lambda name, recipe: (200, {"ok": False, "error": "no"}))
    _points(tab, "nitrate", "glodapv3")
    assert "area could not be read" in _area_read(tab, "mp-held")
    # and it is asked for again the next time
    monkeypatch.setattr(app, "view_data_store_area", really)
    _points(tab, "macrobenthos", "nsbs")
    _points(tab, "nitrate", "glodapv3")
    assert "lon -40 to -20, lat 40 to 50" in _area_read(tab, "mp-held")


def test_a_month_without_the_depth_says_so(page):
    tab, _ = page
    _gridded(tab, "nitrate", "woa23")
    said = tab.inner_text("#mg-held")
    assert "January–May" in said and "June–December" in said and "Only the surface is held for April–May" in said
    tab.select_option("#mg-level", label="50 m")
    tab.wait_for_timeout(300)
    _settled(tab)
    for _ in range(3):
        tab.click("#mg-next")
        tab.wait_for_timeout(300)
        _settled(tab)
    assert tab.inner_text("#mg-when") == "April"
    assert "Only the surface is in the data store for April." in tab.inner_text("#view-matchup-maps")
    # and the month before has it
    tab.click("#mg-prev")
    tab.wait_for_timeout(300)
    _settled(tab)
    assert "Only the surface is in the data store" not in tab.inner_text("#mg-maps") and _maps(tab)


def test_the_decades_of_woa23(page):
    tab, _ = page
    _gridded(tab, "temperature", "woa23")
    assert tab.is_visible("#mg-decade")
    assert tab.locator("#mg-decade option").all_text_contents() == ["1995–2004", "2005–2014"]
    before = _maps(tab)["observation"]["clim"]
    tab.select_option("#mg-decade", label="1995–2004")
    tab.wait_for_timeout(300)
    _settled(tab)
    # (the made-up trend is upwards)
    assert _maps(tab)["observation"]["clim"][1] < before[1]
    tab.select_option("#mg-source", "cobe2")
    _settled(tab)
    assert tab.is_hidden("#mg-decade")


def test_a_dataset_that_is_not_held_has_no_map_but_can_be_added(page):
    tab, _ = page
    _gridded(tab, "phosphate", "woa23")
    assert "Not downloaded" in tab.inner_text("#mg-held") and "Covers 1965–2022." in tab.inner_text("#mg-held")
    assert "Nothing of this dataset is in the data store." in tab.inner_text("#mg-maps") and _maps(tab) == {}
    assert tab.is_hidden("#mg-options") and tab.is_visible("#mg-held .btn")


# ---- adding to it ----

def test_expand_starts_with_everything_and_says_the_years_that_are_not_held(page):
    tab, _ = page
    _gridded(tab, "temperature", "cobe2")
    tab.click("#mg-held .btn")
    tab.wait_for_selector("#store-expand:not([hidden])")
    tab.wait_for_function("document.getElementById('sx-what').textContent.includes('Everything will be fetched: 1850')")
    assert tab.is_hidden("#sx-options")
    tab.click("#sx-part")
    boxes = ("start", "end", "lon_min", "lon_max", "lat_min", "lat_max")
    assert [tab.input_value(f"#sx-{name}") for name in boxes] == [""] * 6
    assert "1850–1999, 2003–" in tab.inner_text("#sx-years-note")
    tab.fill("#sx-lon_min", "-20")
    tab.click("#sx-close")
    # what was typed for one is not for another
    tab.select_option("#mg-source", "woa23")
    _settled(tab)
    tab.click("#mg-held .btn")
    tab.wait_for_selector("#store-expand:not([hidden])")
    assert tab.is_hidden("#sx-options")
    tab.click("#sx-part")
    assert tab.input_value("#sx-lon_min") == "" and tab.is_checked("#sx-water-yes")
    tab.click("#sx-close")


def test_the_map_has_what_was_added_when_it_ends(browser, tmp_path, started):  # noqa: F811
    folder = tmp_path / "mine"
    folder.mkdir()
    root = data_store.prepare(str(folder))
    made.cobe2(root, (2000,))
    tab, app, problems = _window(browser, folder, tmp_path)
    try:
        _gridded(tab, "temperature", "cobe2")
        tab.click("#mg-held .btn")
        tab.click("#sx-part")
        tab.fill("#sx-start", "2001")
        tab.fill("#sx-end", "2001")
        tab.click("#sx-start-job")
        tab.wait_for_selector('#mg-held .store__job[data-status="working"]')
        assert json.loads(started[0][0].args[1])["years"] == [2001, 2001]
        assert int(tab.get_attribute("#mg-step", "max")) == 11
        # as the job would
        made.cobe2(root, (2001,))
        finish(app, app._store_jobs[0])
        tab.wait_for_function("() => document.getElementById('mg-step').max === '23'")
        _settled(tab)
        assert "2000–2001" in tab.inner_text("#mg-held") and tab.locator('#mg-held .store__job[data-status="working"]').count() == 0
        assert tab.input_value("#mg-source") == "cobe2" and _maps(tab)["observation"]["range"] == [-10, 20, 45, 65]
        assert problems == []
    finally:
        tab.close()
        app.close()


# ---- the point data ----

def test_the_point_map_is_of_the_values(page):
    tab, _ = page
    _points(tab, "nitrate", "glodapv3")
    assert tab.is_hidden("#mp-c-layer") and _depths(tab) == ("0", "")
    assert tab.locator("#mp-c-depths .is-oceanval").count() == 1 and tab.evaluate("OceanValMap.state().locations") == 4
    assert "Complete" in tab.inner_text("#mp-held") and tab.locator("#mp-held .btn").count() == 0
    text = tab.inner_text("#view-matchup-points")
    assert "mean of its values" in text and "bias" not in text.lower() and " m," not in tab.inner_text("#ov-map-about")
    _type_depths(tab, "0", "5")
    tab.wait_for_function(f"() => ({MAP_READY})() && document.getElementById('ov-map-about').textContent.includes('17 observations from 0 to 5 m')")
    assert tab.evaluate("OceanValMap.state().locations") == 3
    tab.fill("#mp-to", "")
    tab.press("#mp-to", "Tab")
    tab.wait_for_function(f"() => ({MAP_READY})() && OceanValMap.state().locations === 4")
    # ICES's is never complete, and says why
    _points(tab, "temperature", "ices")
    assert "Partial" in tab.inner_text("#mp-held") and "never marked complete" in tab.inner_text("#mp-held")
    # what is not held has no map
    tab.select_option("#mp-variable", "oxygen")
    tab.wait_for_function("() => document.getElementById('mp-held').textContent.includes('Not downloaded')")
    assert "Nothing of this dataset is in the data store." in tab.inner_text("#view-matchup-points")
    # and one that is has it again
    _points(tab, "macrobenthos", "nsbs")
    assert tab.is_hidden("#mp-c-layer") and tab.is_hidden("#mp-c-depths") and tab.evaluate("OceanValMap.state().locations") == 3


def _depths(tab):
    return tab.input_value("#mp-from"), tab.input_value("#mp-to")


def _type_depths(tab, low, high):
    tab.fill("#mp-from", low)
    tab.fill("#mp-to", high)
    tab.press("#mp-to", "Enter")


def test_the_depths_are_typed(page):
    tab, _ = page
    _points(tab, "nitrate", "glodapv3")
    area = _show_area(tab, -25, -15, 38, 44)
    first = tab.evaluate("OceanValMap.state().shown")
    # what is not a range is said, and the map stays
    _type_depths(tab, "9", "3")
    assert tab.inner_text("#mp-depths-note") == "From must not be deeper than To."
    _type_depths(tab, "x", "3")
    assert "0 or more" in tab.inner_text("#mp-depths-note") and tab.evaluate("OceanValMap.state().shown") == first
    # nothing there: it is said, and the boxes are still to be used
    _type_depths(tab, "20", "30")
    tab.wait_for_function("() => document.getElementById('ov-map-busy-text').textContent === 'There are no observations between 20 and 30 m.'")
    assert tab.is_hidden("#mp-depths-note") and tab.is_hidden("#mp-save") and _depths(tab) == ("20", "30")
    _type_depths(tab, "50", "400")
    tab.wait_for_function(f"() => ({MAP_READY})() && document.getElementById('ov-map-about').textContent.includes('from 50 to 400 m')")
    # of the area that was shown, which is kept
    now = tab.evaluate("OceanValMap.area()")
    # (its latitudes are made to be in proportion, about their middle)
    assert now[:2] == pytest.approx(area[:2]) and sum(now[2:]) == pytest.approx(sum(area[2:])) and tab.is_visible("#mp-save")
    assert tab.locator("#mp-c-depths .is-oceanval").count() == 0
    # and the depths are kept for another dataset
    tab.select_option("#mp-variable", "temperature")
    tab.select_option("#mp-source", "ices")
    tab.wait_for_function("() => document.getElementById('ov-map-busy-text').textContent.includes('between 50 and 400 m')")
    assert _depths(tab) == ("50", "400")


def _colours(tab):
    (one,) = tab.evaluate("OceanValMap.state().colours")
    assert one.pop("same")
    return one


def _limit(tab, id_, text):
    tab.fill(id_, text)
    tab.press(id_, "Enter")


def test_the_colour_scale_is_chosen(page):
    tab, _ = page
    _points(tab, "nitrate", "glodapv3")
    first = _colours(tab)
    assert not first["log"] and not tab.is_checked("#mp-log")
    assert float(tab.get_attribute("#mp-vmin", "placeholder")) == pytest.approx(first["low"], rel=0.01)
    area = _show_area(tab, -25, -15, 38, 44)
    shown = tab.evaluate("OceanValMap.state().shown")
    # one limit, then both, then a logarithmic scale between them
    _limit(tab, "#mp-vmin", "2")
    assert _colours(tab) == {**first, "low": 2}
    _limit(tab, "#mp-vmax", "300")
    tab.check("#mp-log")
    assert _colours(tab) == {"log": True, "low": 2, "high": 300}
    # what cannot be is said, and the colours stay
    for id_, text, said in (("#mp-vmin", "x", "must be numbers"), ("#mp-vmin", "0", "above 0"), ("#mp-vmin", "300", "below the maximum")):
        _limit(tab, id_, text)
        assert said in tab.inner_text("#mp-colours-note") and _colours(tab) == {"log": True, "low": 2, "high": 300}
    _limit(tab, "#mp-vmin", "2")
    assert tab.is_hidden("#mp-colours-note")
    # it is the same map, where it was
    assert tab.evaluate("OceanValMap.state().shown") == shown and tab.evaluate("OceanValMap.area()")[:2] == pytest.approx(area[:2])
    # they are kept for other depths, even when there is nothing at some
    _type_depths(tab, "20", "30")
    tab.wait_for_selector("#mp-c-colours", state="hidden")
    _type_depths(tab, "0", "5")
    tab.wait_for_function(f"() => ({MAP_READY})() && document.getElementById('ov-map-about').textContent.includes('from 0 to 5 m')")
    assert _colours(tab) == {"log": True, "low": 2, "high": 300} and tab.input_value("#mp-vmax") == "300"
    # and not for another variable
    _points(tab, "temperature", "ices")
    now = _colours(tab)
    assert not now["log"] and (now["low"], now["high"]) != (2, 300) and tab.input_value("#mp-vmin") == tab.input_value("#mp-vmax") == ""


def _drawn(tab, i):
    """The colour in the middle of a location's point, as it is on the screen."""
    import io

    from PIL import Image

    tab.wait_for_timeout(400)
    x, y = tab.evaluate(f"OceanValMap.where({i})")
    shot = tab.screenshot(clip={"x": round(x) - 1, "y": round(y) - 1, "width": 2, "height": 2})
    return np.asarray(Image.open(io.BytesIO(shot)).convert("RGB"), dtype=float).mean(axis=(0, 1))


def test_the_points_are_drawn_in_the_colours_chosen(page):
    from matplotlib import colormaps

    tab, _ = page
    _points(tab, "nitrate", "glodapv3")
    value = tab.evaluate("""() => [...Bokeh.index].map((v) => v.model.document.get_model_by_name("mm-locations"))
        .find(Boolean).data.bias[0]""")
    assert value > 0

    def expected(low, high, log=False):
        at = (np.log(value / low) / np.log(high / low)) if log else (value - low) / (high - low)
        return np.array(colormaps["viridis"](float(np.clip(at, 0, 1)))[:3]) * 255

    for low, high in ((value / 2, value * 4), (value / 100, value * 1.2), (value * 2, value * 3), (value / 3, value / 2)):
        _limit(tab, "#mp-vmin", "")
        _limit(tab, "#mp-vmax", repr(high))
        _limit(tab, "#mp-vmin", repr(low))
        for log in (False, True):
            tab.set_checked("#mp-log", log)
            assert _colours(tab)["log"] is log and _drawn(tab, 0) == pytest.approx(expected(low, high, log), abs=6), (low, high, log)


def test_a_tick_waits_for_a_limit_it_can_be_used_with(page):
    tab, _ = page
    _points(tab, "nitrate", "glodapv3")
    first = _colours(tab)
    _limit(tab, "#mp-vmin", "0")
    tab.check("#mp-log")
    assert "above 0" in tab.inner_text("#mp-colours-note") and not _colours(tab)["log"]
    _limit(tab, "#mp-vmin", "")
    assert tab.is_hidden("#mp-colours-note") and _colours(tab)["log"]
    tab.uncheck("#mp-log")
    assert _colours(tab) == first


def test_the_observations_selected_are_saved(page, tmp_path):
    tab, _ = page
    _points(tab, "nitrate", "glodapv3")
    assert tab.inner_text("#mp-save").strip() == "Save observations"
    _type_depths(tab, "0", "5")
    tab.wait_for_function(f"() => ({MAP_READY})() && document.getElementById('ov-map-about').textContent.includes('from 0 to 5 m')")
    west, east, south, north = _show_area(tab, -25, -15, 38, 44)
    # (it opens where oceanval was run from)
    _save_window(tab)
    assert tab.inner_text("#picker-title") == "Save the observations"
    tab.fill("#picker-name", "mine")
    tab.wait_for_function("() => !document.getElementById('picker-choose').disabled")
    tab.click("#picker-choose")
    tab.wait_for_selector("#picker", state="hidden")
    rows = made.glodapv3_rows()
    expected = rows[rows.lon.between(west, east) & rows.lat.between(south, north) & (rows.depth <= 5)]
    _toast(tab, f"Saved {len(expected)} observations to mine.csv")
    saved = pd.read_csv(tmp_path / "mine.csv")
    pd.testing.assert_frame_equal(saved, expected.reset_index(drop=True), check_dtype=False)
    assert len(saved) == 16


def _years(tab):
    return tab.input_value("#mp-year-from"), tab.input_value("#mp-year-to")


def _until_drawn_of(tab, locations):
    tab.wait_for_function(f"() => ({MAP_READY})() && OceanValMap.state().locations === {locations}")


def test_the_years_are_chosen(page, tmp_path):
    tab, _ = page
    _points(tab, "nitrate", "glodapv3")
    assert tab.is_visible("#mp-c-years") and _years(tab) == ("2001", "2003")
    assert tab.locator("#mp-year-from option").all_text_contents() == ["2001", "2002", "2003"]
    rows = made.glodapv3_rows()
    tab.select_option("#mp-year-to", "2001")
    _until_drawn_of(tab, len(rows[rows.year == 2001].groupby(["lon", "lat"])))
    assert _years(tab) == ("2001", "2001")
    # a From after the To takes the To with it
    tab.select_option("#mp-year-from", "2002")
    _until_drawn_of(tab, len(rows[rows.year == 2002].groupby(["lon", "lat"])))
    assert _years(tab) == ("2002", "2002")
    # and those are what is saved
    _save_window(tab)
    tab.fill("#picker-name", "mine")
    tab.wait_for_function("() => !document.getElementById('picker-choose').disabled")
    tab.click("#picker-choose")
    tab.wait_for_selector("#picker", state="hidden")
    assert set(pd.read_csv(tmp_path / "mine.csv").year) == {2002}
    # another dataset starts with all of its own
    _points(tab, "temperature", "ices")
    assert _years(tab) == ("1999", "2001")
    _points(tab, "nitrate", "glodapv3")
    assert _years(tab) == ("2001", "2003")


def test_a_validations_pages_are_as_they_were_after_the_stores(browser, store, tmp_path):
    """The two share their pages: one is not left with the other's words."""
    import matchup_files

    matchup_files.gridded(str(tmp_path))
    tab, app, problems = _window(browser, store, tmp_path)
    try:
        _gridded(tab, "nitrate", "nsbc")
        for _ in range(2):
            tab.click("#back-open")
            tab.wait_for_timeout(200)
        tab.click("#home-viewer")
        tab.click("#menu-matchups")
        tab.click("#matchups-gridded:not([disabled])")
        tab.wait_for_selector("#view-matchup-maps:not([hidden])")
        _settled(tab)
        assert set(_maps(tab)) == {"model", "observation", "difference"}
        assert tab.is_hidden("#mg-held") and tab.inner_text("#mg-source-label") == "Observations"
        assert tab.locator("#mg-variable optgroup").count() == 0
        assert problems == []
    finally:
        tab.close()
        app.close()


def test_the_pages_in_the_dark(page):
    tab, _ = page
    tab.click("#appearance-toggle")
    tab.wait_for_function("() => document.documentElement.dataset.theme === 'dark'")
    _gridded(tab, "temperature", "cobe2")
    light = lambda selector: tab.evaluate("(s) => getComputedStyle(document.querySelector(s)).color.match(/\\d+/g).slice(0, 3).reduce((a, b) => a + Number(b), 0) / 3", selector)
    tab.wait_for_selector("#mg-held li")
    for selector in ("#mg-held .is-state", "#mg-held p", "#mg-held li", "#mg-source-label"):
        assert light(selector) > 150, selector
    tab.click("#appearance-toggle")
