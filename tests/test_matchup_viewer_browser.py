"""View simulation output's existing validation in a browser: the page that asks what to view, the one that asks where the
validation is, and the pages of its gridded matchups (MatchupMaps in oceanval_app.html) and of its point matchups
(MatchupPoints, with the report's data/matchup_map.js). Skipped where Chromium is not installed. tests/test_matchup_viewer.py
checks the values."""

import os

import matchup_files as made
import pandas as pd
import pytest
from test_app import leftover_dir  # noqa: F401 (autouse)
from test_matchup_map import profiles, surface

from oceanval.app import App


@pytest.fixture(scope="module")
def validation(tmp_path_factory):
    folder = str(tmp_path_factory.mktemp("validation"))
    made.gridded(folder, depths=made.DEPTHS)
    made.gridded(folder, "temperature", "OSTIA", years=(2001, 2002), climatology=False, unit="degC")
    made.gridded(folder, "temperature", "WOA23", unit="degC")
    made.gridded(folder, "chlorophyll", "OCCCI", scale=0.02, unit="mg/m^3")
    made.point(folder, profiles())
    made.point(folder, surface(), layer="surface")
    made.point(folder, surface(), "salinity", "GLODAPv3", "surface", "psu")
    return folder


@pytest.fixture
def page(browser, validation):
    """(the page, the app) on the landing page, which must not have had an error by the end of the test."""
    app = App(cwd=validation)
    app.leftovers_asked = True
    url = app.start()
    tab = browser.new_page(viewport={"width": 1400, "height": 900})
    tab.set_default_timeout(20000)
    problems = []
    tab.on("pageerror", lambda error: problems.append(str(error)))
    tab.on("console", lambda said: problems.append(said.text) if said.type == "error" else None)
    try:
        tab.goto(url)
        tab.wait_for_selector("#view-home:not([hidden])")
        yield tab, app
        assert problems == []
    finally:
        tab.close()
        app.close()


def _menu(tab):
    tab.click("#home-viewer")
    tab.click("#menu-matchups")
    tab.wait_for_selector("#view-matchups-menu:not([hidden])")


def _settled(tab):
    tab.wait_for_function("() => document.getElementById('mg-maps').getAttribute('aria-busy') === 'false'")


def _gridded(tab, variable=None):
    _menu(tab)
    tab.click("#matchups-gridded")
    tab.wait_for_selector("#view-matchup-maps:not([hidden])")
    _settled(tab)
    if variable:
        tab.select_option("#mg-variable", variable)
        _settled(tab)


def _maps(tab):
    """What is on show in each map, by its name: its ranges, its colours' limits, where its frame is on the screen, and how
    many crosses and rings are on it."""
    return tab.evaluate("""() => Object.fromEntries(Object.values(Bokeh.index).filter((v) => v.model && v.model.type === "Figure").map((view) => {
        let node = view.el;
        while (node && !(node.dataset && node.dataset.map)) node = node.parentNode || node.host;
        if (!node || !node.offsetParent) return null;
        const m = view.model, all = m.renderers.map((r) => r.glyph && r.glyph.color_mapper).filter(Boolean), out = view.el.getBoundingClientRect(), f = view.frame.bbox;
        const count = (name) => m.document.get_model_by_name(name).data.x.length;
        return [node.dataset.map, { range: [m.x_range.start, m.x_range.end, m.y_range.start, m.y_range.end], clim: [all[0].low, all[0].high],
          type: all[0].type, frame: [out.left + f.left, out.top + f.top, f.width, f.height], cross: count("vw-cross"), mark: count("vw-mark") }];
      }).filter(Boolean))""")


def _over(tab, name, lon, lat):
    one = _maps(tab)[name]
    (x0, x1, y0, y1), (left, top, width, height) = one["range"], one["frame"]
    return left + (lon - x0) / (x1 - x0) * width, top + (y1 - lat) / (y1 - y0) * height


def _read(tab):
    """Waits until a location's plot is all read and drawn."""
    tab.wait_for_function(
        "() => document.getElementById('spot-wait').hidden && document.getElementById('spot-reading').hidden && document.querySelector('.spot__stage .bk-Figure')"
    )


# ---- the way there ----

def test_the_two_menus_and_the_way_back(page):
    tab, app = page
    tab.click("#home-viewer")
    tab.wait_for_selector("#view-viewer-menu:not([hidden])")
    assert tab.locator("#view-viewer-menu .choice__title").all_text_contents() == ["netCDF files", "Existing validation"]
    # netCDF files is the viewer there was
    tab.click("#menu-viewer")
    tab.wait_for_selector("#vw-setup-pop:not([hidden])")
    tab.click("#back-open")
    tab.wait_for_selector("#view-viewer-menu:not([hidden])")
    tab.click("#menu-matchups")
    tab.wait_for_selector("#matchups-gridded:not([disabled])")
    assert tab.locator("#view-matchups-menu .choice__title").all_text_contents() == ["Gridded matchups", "Point matchups"]
    assert tab.locator("#view-matchups-menu .choice__text").all_text_contents() == ["Chlorophyll, Nitrate, Temperature", "Salinity, Temperature"]
    assert tab.get_attribute("#mu-data_dir", "placeholder") == app.cwd and tab.input_value("#mu-data_dir") == ""
    for step in ("#view-viewer-menu", "#view-home"):
        tab.click("#back-open")
        tab.wait_for_selector(f"{step}:not([hidden])")


def test_a_directory_typed(page, tmp_path):
    tab, app = page
    made.gridded(str(tmp_path / "one"))
    (tmp_path / "none").mkdir()
    _menu(tab)
    tab.fill("#mu-data_dir", str(tmp_path / "missing"))
    tab.wait_for_function("() => document.getElementById('mu-found').textContent.includes('There is no directory at this path.')")
    assert tab.is_disabled("#matchups-gridded") and tab.is_disabled("#matchups-point")
    tab.fill("#mu-data_dir", str(tmp_path / "none"))
    tab.wait_for_function("() => document.getElementById('mu-found').textContent.includes('No matchups found')")
    tab.fill("#mu-data_dir", str(tmp_path / "one"))
    tab.wait_for_selector("#matchups-gridded:not([disabled])")
    assert tab.is_disabled("#matchups-point") and tab.inner_text("#matchups-point .choice__text") == "There are no point matchups here"
    assert tab.inner_text("#mu-found") == ""
    tab.click("#matchups-gridded")
    _settled(tab)
    assert app.matchups_dir == str(tmp_path / "one") and tab.locator("#mg-variable option").count() == 1
    # it is there on the way back
    tab.click("#back-open")
    tab.wait_for_selector("#matchups-gridded:not([disabled])")
    assert tab.input_value("#mu-data_dir") == str(tmp_path / "one")


# ---- gridded ----

def test_the_three_maps_are_shown_on_one_scale(page):
    tab, _ = page
    _gridded(tab)
    maps = _maps(tab)
    assert sorted(maps) == ["difference", "model", "observation"] and tab.locator("#mg-views").count() == 0
    assert maps["model"]["clim"] == maps["observation"]["clim"] and maps["model"]["range"] == pytest.approx(maps["observation"]["range"])
    # chlorophyll, which starts logarithmic
    assert tab.is_checked("#mg-log") and maps["model"]["type"] == "LogColorMapper"
    assert tab.locator("#mg-maps .vw-panel__title:visible").all_text_contents() == ["Model", "Observations (OCCCI)", "Model minus observations"]
    assert tab.locator("#mg-maps .vw-panel__at").count() == 0 and tab.inner_text("#mg-when") == "January"
    assert tab.is_hidden("#mg-c-level") and tab.is_visible("#mg-c-limit")
    # a scale of its own for this time, and one of the user's
    tab.click("#mg-scales [data-scale=each]")
    _settled(tab)
    assert _maps(tab)["model"]["clim"][0] > maps["model"]["clim"][0]
    tab.click("#mg-scales [data-scale=fixed]")
    tab.fill("#mg-vmin", "0.1")
    tab.fill("#mg-vmax", "0.05")
    assert "is-invalid" in tab.get_attribute("#mg-vmin", "class")
    tab.fill("#mg-vmax", "0.5")
    _settled(tab)
    assert _maps(tab)["observation"]["clim"] == [0.1, 0.5]
    # another variable has its own colours, and these are kept for this one
    tab.select_option("#mg-variable", "temperature")
    _settled(tab)
    assert not tab.is_checked("#mg-log") and tab.get_attribute("#mg-scales [data-scale=all]", "aria-pressed") == "true"
    assert tab.locator("#mg-source option").all_text_contents() == ["OSTIA", "WOA23"]
    tab.select_option("#mg-variable", "chlorophyll")
    _settled(tab)
    assert _maps(tab)["observation"]["clim"] == [0.1, 0.5]


def test_time_and_depth_keep_the_place(page):
    tab, _ = page
    _gridded(tab, "nitrate")
    assert tab.locator("#mg-level option").all_text_contents() == ["Surface", "5 m", "50 m", "200 m", "1000 m"]
    # zoomed on one, the other is there too
    tab.mouse.move(*_over(tab, "observation", 20, 20))
    for _ in range(3):
        tab.mouse.wheel(0, -240)
        tab.wait_for_timeout(120)
    tab.wait_for_timeout(300)
    maps = _maps(tab)
    zoomed = maps["observation"]["range"]
    assert zoomed[1] - zoomed[0] < 300 and maps["model"]["range"] == pytest.approx(zoomed)
    tab.click("#mg-next")
    _settled(tab)
    assert tab.inner_text("#mg-when") == "February"
    tab.locator("body").press("ArrowRight")
    _settled(tab)
    assert tab.inner_text("#mg-when") == "March"
    # the depths' file is cut to another part of the grid
    tab.select_option("#mg-level", "2")
    _settled(tab)
    assert tab.inner_text("#mg-when") == "March" and tab.input_value("#mg-level") == "2"
    for one in _maps(tab).values():
        assert one["range"] == pytest.approx(zoomed)
    # another variable of the same source is of the same time; without the depths, it is of the surface
    tab.select_option("#mg-variable", "temperature")
    _settled(tab)
    assert tab.input_value("#mg-source") == "WOA23"
    assert tab.inner_text("#mg-when") == "March" and tab.is_hidden("#mg-c-level")
    # a source without that time starts at its first
    tab.select_option("#mg-source", "OSTIA")
    _settled(tab)
    assert tab.inner_text("#mg-when") == "January 2001"


def test_the_difference_and_the_values_at_the_pointer(page):
    tab, _ = page
    _gridded(tab, "nitrate")
    maps = _maps(tab)
    assert sorted(maps) == ["difference", "model", "observation"]
    assert maps["difference"]["clim"] == pytest.approx([-1, 1], abs=1e-3)
    x, y = _over(tab, "model", 35, 25)
    tab.mouse.move(x - 4, y)
    tab.mouse.move(x, y)
    value, seen = made.model_at(35, 25, 1), float(made.observed_at(35, 25, 1))
    wanted = f"model {value:.3g}, observations {seen:.3g}, difference 1 (mmol m⁻³)"
    tab.wait_for_function("(text) => document.getElementById('mg-values').textContent.includes(text)", arg=wanted)
    maps = _maps(tab)
    # the pointer is shown on its own map alone
    assert {one["cross"] for one in maps.values()} == {0}
    tab.fill("#mg-limit", "4")
    _settled(tab)
    assert _maps(tab)["difference"]["clim"] == [-4, 4]


def test_a_click_opens_the_plots_of_both(page):
    tab, app = page
    _gridded(tab, "nitrate")
    # land
    tab.mouse.click(*_over(tab, "model", -105, -65))
    tab.wait_for_function("() => document.body.textContent.includes('There is no data there.')")
    assert tab.is_hidden("#spot-dialog")
    # (either map can be clicked)
    tab.mouse.click(*_over(tab, "observation", -25, 25))
    tab.wait_for_selector("#spot-dialog:not([hidden])")
    assert tab.locator("#spot-choices .choice__title").all_text_contents() == ["Seasonal cycle", "Depth profile at selected time", "Mean depth profile"]
    assert {one["mark"] for one in _maps(tab).values()} == {1}
    tab.click("#spot-choices [data-kind=seasonal]")
    _read(tab)
    assert tab.inner_text("#spot-title") == "Nitrate concentration (mmol m⁻³)" and tab.inner_text("#spot-where") == "25°W, 25°N"
    tab.wait_for_selector("#spot-level-box:not([hidden])")
    tab.select_option("#spot-level", "1")
    tab.wait_for_timeout(200)
    _read(tab)
    # the profile, a month on: the maps stay where they are
    tab.click("#spot-next")
    _read(tab)
    assert tab.inner_text("#spot-when") == "January"
    tab.click("#spot-later")
    tab.wait_for_timeout(200)
    _read(tab)
    assert tab.inner_text("#spot-when") == "February" and tab.inner_text("#mg-when") == "January"
    assert tab.is_hidden("#spot-error")
    tab.keyboard.press("Escape")
    tab.wait_for_selector("#spot-dialog", state="hidden")
    assert {one["mark"] for one in _maps(tab).values()} == {0}
    # what was chosen is there on the way back
    tab.click("#mg-next")
    _settled(tab)
    tab.click("#back-open")
    tab.click("#matchups-gridded")
    _settled(tab)
    assert tab.input_value("#mg-variable") == "nitrate" and tab.inner_text("#mg-when") == "February"


def test_a_click_with_one_plot_opens_on_it(page):
    tab, _ = page
    _gridded(tab, "chlorophyll")
    tab.mouse.click(*_over(tab, "model", 25, 25))
    tab.wait_for_selector("#spot-dialog:not([hidden])")
    _read(tab)
    assert tab.inner_text("#spot-kind") == "Seasonal cycle" and tab.locator("#spot-choices .choice:visible").count() == 0
    # the keyboard is in it
    tab.keyboard.press("Escape")
    tab.wait_for_selector("#spot-dialog", state="hidden")


def test_a_click_on_the_difference_opens_the_bias(page):
    tab, _ = page
    _gridded(tab, "nitrate")
    tab.mouse.click(*_over(tab, "difference", 25, 25))
    tab.wait_for_selector("#spot-dialog:not([hidden])")
    _read(tab)
    assert tab.inner_text("#spot-title") == "Nitrate concentration bias (mmol m⁻³)"
    assert tab.inner_text("#spot-kind") == "Time series of the bias" and tab.is_hidden("#spot-next") and tab.is_hidden("#spot-error")
    tab.select_option("#spot-level", "1")
    tab.wait_for_timeout(200)
    _read(tab)
    assert tab.is_hidden("#spot-error")
    tab.keyboard.press("Escape")
    tab.wait_for_selector("#spot-dialog", state="hidden")
    # the others are as they were
    tab.mouse.click(*_over(tab, "model", 25, 25))
    tab.wait_for_selector("#spot-choices .choice")
    assert tab.locator("#spot-choices .choice").count() == 3


# ---- point ----

def _points(tab):
    tab.wait_for_function("() => window.OceanValMap && OceanValMap.state().ready")
    return tab.evaluate("OceanValMap.state()")


def test_the_point_matchups(page):
    tab, app = page
    _menu(tab)
    tab.click("#matchups-point")
    shown = _points(tab)
    assert shown["locations"] == 2 and tab.locator("#mp-variable option").all_text_contents() == ["Salinity", "Temperature"]
    assert tab.is_hidden("#mp-c-layer")
    tab.select_option("#mp-variable", "temperature")
    tab.wait_for_function("(id) => OceanValMap.state().ready && OceanValMap.state().shown !== id", arg=shown["shown"])
    # two layers of it, so there is a choice of them, starting with the one that was looked at
    assert tab.locator("#mp-layer option").all_text_contents() == ["Through the water column", "At the surface"]
    shown = _points(tab)
    assert tab.input_value("#mp-layer") == "surface" and shown["locations"] == 2 and tab.is_hidden("#mp-c-depths")
    assert tab.is_hidden("#mp-c-colours")
    tab.select_option("#mp-layer", "all")
    tab.wait_for_function("(id) => OceanValMap.state().ready && OceanValMap.state().shown !== id", arg=shown["shown"])
    assert _points(tab)["locations"] == 4
    # through the water column there are depths to choose, all of them to start with
    assert tab.is_visible("#mp-c-depths") and tab.input_value("#mp-from") == tab.input_value("#mp-to") == ""
    tab.fill("#mp-from", "10")
    tab.press("#mp-from", "Enter")
    tab.wait_for_function("() => OceanValMap.state().ready && OceanValMap.state().locations === 2")
    assert "from 10 m down" in tab.inner_text("#ov-map-about")
    tab.fill("#mp-from", "")
    tab.press("#mp-from", "Enter")
    tab.wait_for_function("() => OceanValMap.state().ready && OceanValMap.state().locations === 4")
    tab.click("#ov-map-months")
    boxes = tab.locator("#ov-map-month-list label")
    assert boxes.all_inner_texts() == ["All months", "March", "July"]
    tab.get_by_label("March").uncheck()
    assert _points(tab)["locations"] == 3 and tab.inner_text("#ov-map-about").startswith("3 locations, 6 matchups")
    tab.get_by_label("All months").check()
    assert tab.inner_text("#ov-map-months") == "All months"
    # Escape closes the list
    tab.keyboard.press("Escape")
    assert tab.is_hidden("#ov-map-month-list")
    # the station with three profiles
    at = _points(tab)["kinds"].index(2)
    tab.mouse.click(*tab.evaluate(f"OceanValMap.where({at})"))
    tab.wait_for_function("() => { const drawn = OceanValMap.state().drawn; return drawn && drawn.depth.length === 3; }")
    assert tab.inner_text("#ov-map-count") == "1 of 3" and tab.inner_text("#ov-map-dialog-when") == "4 March 2001"
    tab.click("#ov-map-next")
    assert tab.inner_text("#ov-map-count") == "2 of 3" and tab.inner_text("#ov-map-dialog-when") == "9 March 2002"
    assert tab.evaluate("OceanValMap.state().drawn.model") == pytest.approx([10.98, 10.6, 9.0], abs=1e-3)
    # the page behind cannot be reached until it is closed
    assert tab.evaluate("document.querySelector('main').inert")
    tab.keyboard.press("Escape")
    assert tab.is_hidden("#ov-map-dialog") and not tab.evaluate("document.querySelector('main').inert")
    tab.click("#back-open")
    tab.wait_for_selector("#view-matchups-menu:not([hidden])")
    assert app._points_folder is None and tab.evaluate("OceanValMap.state().shown") is None
    # and again
    tab.wait_for_selector("#matchups-point:not([disabled])")
    tab.click("#matchups-point")
    assert _points(tab)["locations"] == 4 and tab.input_value("#mp-variable") == "temperature"


def _temperature_profiles(tab):
    """The map of the temperature matchup through the water column."""
    _menu(tab)
    tab.click("#matchups-point")
    shown = _points(tab)
    tab.select_option("#mp-variable", "temperature")
    tab.wait_for_function("(id) => OceanValMap.state().ready && OceanValMap.state().shown !== id", arg=shown["shown"])
    shown = _points(tab)
    if tab.input_value("#mp-layer") != "all":
        tab.select_option("#mp-layer", "all")
        tab.wait_for_function("(id) => OceanValMap.state().ready && OceanValMap.state().shown !== id", arg=shown["shown"])
        _points(tab)


def _show_area(tab, west, east, south, north):
    """Show that area of the point map, and return the longitudes and latitudes it then shows."""
    found = """[...Bokeh.index].find((view) => view.frame && view.model.x_range.name === "mm-x").model"""
    tab.evaluate(f"""([west, east, south, north]) => {{
        const figure = {found};
        figure.x_range.setv({{start: west, end: east}});
        figure.y_range.setv({{start: south, end: north}});
    }}""", [west, east, south, north])
    tab.wait_for_timeout(300)
    return tab.evaluate(f"""() => {{
        const figure = {found};
        return [figure.x_range.start, figure.x_range.end, figure.y_range.start, figure.y_range.end];
    }}""")


def _save_window(tab):
    tab.click("#mp-save")
    tab.wait_for_selector("#picker:not([hidden])")
    tab.wait_for_selector("#picker-list .picker__row")


def _toast(tab, text):
    tab.wait_for_function("text => { const t = document.getElementById('toast'); return !t.hidden && t.textContent === text; }",
                          arg=text)


def test_the_matchups_selected_on_the_map_are_saved(page):
    tab, app = page
    _temperature_profiles(tab)
    _save_window(tab)
    # it opens where oceanval was run from, with no name, which it asks for
    assert tab.inner_text("#picker-title") == "Save the matchups"
    assert tab.inner_text("#picker-crumbs .crumb.is-current") == os.path.basename(app.cwd)
    assert tab.inner_text("#picker-info") == "4 locations in the area on the map: all months."
    assert tab.input_value("#picker-name") == "" and tab.is_disabled("#picker-choose")
    assert tab.inner_text("#picker-choose") == "Save"
    tab.wait_for_selector("#picker-name.is-needed")
    assert tab.evaluate("document.activeElement.id") == "picker-name"
    # Backspace in the name is the name's, and does not go up a directory
    tab.keyboard.type("all_of_itt")
    tab.keyboard.press("Backspace")
    assert tab.input_value("#picker-name") == "all_of_it" and tab.is_enabled("#picker-choose")
    assert tab.inner_text("#picker-crumbs .crumb.is-current") == os.path.basename(app.cwd)
    tab.click("#picker-choose")
    tab.wait_for_selector("#picker", state="hidden")
    _toast(tab, "Saved 14 matchups to all_of_it.csv")
    saved = os.path.join(app.cwd, "all_of_it.csv")
    pd.testing.assert_frame_equal(pd.read_csv(saved), profiles(), check_dtype=False)
    assert not tab.evaluate("document.querySelector('main').inert")

    # July only, without the westernmost location
    tab.click("#ov-map-months")
    tab.get_by_label("All months").uncheck()
    tab.get_by_label("July").check()
    tab.keyboard.press("Escape")
    west, east, south, north = _show_area(tab, -3.5, -0.5, 49.0, 51.0)
    july = profiles().query("month == 7")
    inside = july[july.lon.between(west, east) & july.lat.between(south, north)]
    assert 0 < len(inside) < len(july)
    places = len(inside[["lon", "lat"]].drop_duplicates())
    assert tab.inner_text("#ov-map-about").startswith(f"{places} locations, {len(inside)} matchups")
    _save_window(tab)
    assert tab.inner_text("#picker-info") == f"{places} locations in the area on the map: July."
    assert tab.input_value("#picker-name") == ""
    # the file saved before is there, and its name is taken at a click: replacing it has to be ticked
    tab.click("#picker-list .picker__row:has-text('all_of_it.csv')")
    assert tab.input_value("#picker-name") == "all_of_it.csv"
    tab.click("#picker-choose")
    tab.wait_for_selector("#picker-replace-row:not([hidden])")
    assert tab.inner_text("#picker-replace-text") == "Required: tick to replace all_of_it.csv, or you cannot continue"
    assert tab.is_disabled("#picker-choose") and len(pd.read_csv(saved)) == 14
    tab.wait_for_selector("#picker-replace.is-needed")
    tab.check("#picker-replace")
    tab.click("#picker-choose")
    tab.wait_for_selector("#picker", state="hidden")
    _toast(tab, f"Saved {len(inside)} matchups to all_of_it.csv")
    pd.testing.assert_frame_equal(pd.read_csv(saved), inside.reset_index(drop=True), check_dtype=False)
    os.remove(saved)

    # Enter saves too, and a change of name takes the tick away
    _save_window(tab)
    tab.keyboard.type("by_enter")
    tab.keyboard.press("Enter")
    tab.wait_for_selector("#picker", state="hidden")
    assert len(pd.read_csv(os.path.join(app.cwd, "by_enter.csv"))) == len(inside)
    _save_window(tab)
    tab.fill("#picker-name", "by_enter")
    tab.click("#picker-choose")
    tab.wait_for_selector("#picker-replace-row:not([hidden])")
    tab.fill("#picker-name", "another")
    assert tab.is_hidden("#picker-replace-row") and tab.is_enabled("#picker-choose")
    tab.keyboard.press("Escape")
    assert tab.is_hidden("#picker") and not os.path.exists(os.path.join(app.cwd, "another.csv"))
    os.remove(os.path.join(app.cwd, "by_enter.csv"))


def test_nothing_is_saved_in_the_matchups_folder_or_when_nothing_is_selected(page):
    tab, app = page
    _temperature_profiles(tab)
    _save_window(tab)
    tab.click("#picker-list .picker__row:has-text('oceanval_matchups')")
    tab.wait_for_function("() => document.getElementById('picker-info').textContent.startsWith('Choose a directory outside')")
    tab.fill("#picker-name", "x")
    assert tab.is_disabled("#picker-choose")
    tab.click("#picker-cancel")
    # no month ticked, and then no location in the area shown
    tab.click("#ov-map-months")
    tab.get_by_label("All months").uncheck()
    tab.keyboard.press("Escape")
    tab.click("#mp-save")
    _toast(tab, "No months are ticked, so there are no matchups to save.")
    assert tab.is_hidden("#picker")
    tab.click("#ov-map-months")
    tab.get_by_label("All months").check()
    tab.keyboard.press("Escape")
    _show_area(tab, -3.8, -3.4, 49.6, 49.8)
    assert tab.inner_text("#ov-map-about") == "No matchups in the area shown"
    tab.click("#mp-save")
    _toast(tab, "There are no matchups in the area shown.")
    assert tab.is_hidden("#picker")
    # the window that chooses a directory is as it was
    tab.click("#back-open")
    tab.wait_for_selector("#view-matchups-menu:not([hidden])")
    tab.click('[data-browse="mu-data_dir"]')
    tab.wait_for_selector("#picker-list .picker__row")
    assert tab.is_hidden("#picker-save") and tab.inner_text("#picker-choose") == "Choose this directory"
    assert tab.is_enabled("#picker-choose")
    tab.click("#picker-cancel")


@pytest.mark.parametrize("width", [1000, 1400])
def test_the_pages_fit_the_window(page, width):
    tab, _ = page
    tab.set_viewport_size({"width": width, "height": 900})
    _gridded(tab, "nitrate")
    assert tab.evaluate("document.documentElement.scrollWidth") <= width
    for name, one in _maps(tab).items():
        assert one["frame"][2] > 100, name
    tab.click("#back-open")
    tab.click("#matchups-point")
    _points(tab)
    assert tab.evaluate("document.documentElement.scrollWidth") <= width
