"""A panel of the simulation viewer in a browser, with a dataset of the observational datastore in it: the choice of what a
panel is to show, the lists of datasets, Expand, and the maps moving together with a simulation's. On the made-up store of
store_files.py. tests/test_viewer_store.py checks the values. Skipped where Chromium is not installed."""

import json
import os

import pytest
import store_files as made
from test_app import leftover_dir  # noqa: F401 (autouse)
from test_store_expand import finish, started  # noqa: F401
from test_viewer_linked import _at, _link, _list, _maps, _of, _plotted, _read, _settled, _values, part
from test_viewer_linked_point import run
from viewer_pages import add_files, ask_for_files, ask_for_store

from oceanval import data_store
from oceanval.app import App

NSBC = "Nitrate concentration (North Sea Biogeochemical Climatology)"


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    folder = tmp_path_factory.mktemp("store")
    made.fill(folder)
    return folder


def _window(browser, folder, tmp_path):
    """(the page, the app, the errors the page has had) on the viewer, with one panel that shows nothing yet."""
    with open(os.environ["OCEANVALRC"], "w") as file:
        json.dump({"settings": {"data_store": str(folder)}} if folder else {}, file)
    app = App(cwd=str(tmp_path))
    app.leftovers_asked = True
    url = app.start()
    tab = browser.new_page(viewport={"width": 1500, "height": 950})
    tab.set_default_timeout(20000)
    problems = []
    tab.on("pageerror", lambda error: problems.append(str(error)))
    tab.on("console", lambda said: problems.append(said.text) if said.type == "error" else None)
    tab.goto(url)
    tab.click("#home-viewer")
    tab.click("#menu-viewer")
    tab.wait_for_selector(part(1, "choose"), state="visible")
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


def _drawn(tab, number):
    """Waits for a panel's map."""
    tab.wait_for_selector(f"{part(number, 'plot-wrap')} [class^=bk]")
    _settled(tab)


def _dataset(tab, number, variable, recipe):
    """Picks a dataset of a panel's lists."""
    for name, value in (("ds-variable", variable), ("ds-source", recipe)):
        if tab.input_value(part(number, name)) != value:
            tab.select_option(part(number, name), value)
    _settled(tab)


def _title(tab, number):
    return tab.text_content(part(number, "title"))


def _simulation(tab, app, folder, number=1, name="thetao"):
    """A panel that shows nothing yet has a simulation, and the map of a variable of it."""
    ask_for_files(tab, number)
    tab.fill("#f-simdir", folder)
    tab.wait_for_function("() => !document.getElementById('vw-apply').disabled")
    tab.click("#vw-apply")
    tab.wait_for_selector(part(number, "body"), state="visible")
    for _ in range(300):
        if app.viewers[number].catalogue.times_complete and app.viewers[number].times is None:
            break
        tab.wait_for_timeout(50)
    tab.click(f"{part(number, 'list')} li[data-name={name}] .vw-list__name")
    _settled(tab)


# ---- what a panel is to show ----

def test_every_panel_asks_what_to_show(page, tmp_path):
    tab, app = page
    # the first too: two buttons as large as each other, and nothing else
    buttons = tab.locator(f"{part(1, 'choose')} button")
    assert buttons.all_text_contents() == ["netCDF files", "Observational datastore"]
    boxes = [buttons.nth(at).bounding_box() for at in (0, 1)]
    assert boxes[0]["width"] == boxes[1]["width"] and boxes[0]["height"] == boxes[1]["height"] and boxes[0]["y"] == boxes[1]["y"]
    assert tab.is_hidden("#vw-setup-pop") and tab.is_hidden(part(1, "body")) and tab.is_hidden("#vw-add")
    # the box of netCDF files has a way back to them, and keeps what was typed in it
    ask_for_files(tab)
    assert tab.is_hidden(part(1, "choose"))
    tab.fill("#f-simdir", str(tmp_path))
    tab.click("#vw-setup-back")
    tab.wait_for_selector(part(1, "choose"), state="visible")
    assert tab.is_hidden("#vw-setup-pop") and app.viewers[1].source is None
    ask_for_files(tab)
    assert tab.input_value("#f-simdir") == str(tmp_path)
    tab.click("#vw-setup-back")
    # the datastore has no box: what it holds first is mapped at once
    ask_for_store(tab)
    _drawn(tab, 1)
    assert tab.is_hidden("#vw-setup-pop") and tab.is_visible(part(1, "remove")) and tab.is_visible("#vw-add")
    assert app.viewers[1].dataset and _title(tab, 1) == app.viewers[1].title
    # closing it asks again
    tab.click(part(1, "remove"))
    tab.wait_for_selector(part(1, "choose"), state="visible")
    assert tab.is_hidden(part(1, "remove")) and tab.is_hidden(part(1, "body"))


def test_the_lists_are_those_of_the_datastores_page(page):
    tab, app = page
    ask_for_store(tab)
    _drawn(tab, 1)
    groups = "(node) => [...node.children].map((g) => [g.label, [...g.children].map((o) => o.value)])"
    held, missing = tab.locator(part(1, "ds-variable")).evaluate(groups)
    assert held[0] == "In the data store" and {"temperature", "nitrate"} <= set(held[1]) and missing[0] == "Not downloaded"
    # no list of variables, or missing value, as a simulation has
    assert tab.is_hidden(part(1, "search")) and tab.is_hidden(part(1, "missing"))
    _dataset(tab, 1, "nitrate", "woa23")
    assert _title(tab, 1) == "Nitrate concentration (World Ocean Atlas 2023)"
    assert "Partial" in tab.inner_text(part(1, "ds-held")) and tab.text_content(part(1, "ds-about")) == "Climatology."
    assert tab.text_content(part(1, "when")) == "January" and tab.input_value(part(1, "level")) == "0"
    assert tab.is_visible(part(1, "units-change"))
    # the time and depth stay as another dataset is picked, if it has them
    tab.click(part(1, "next"))
    tab.select_option(part(1, "level"), "2")
    _settled(tab)
    _dataset(tab, 1, "temperature", "woa23")
    assert tab.text_content(part(1, "when")) == "February" and tab.input_value(part(1, "level")) == "2"
    assert tab.locator(f"{part(1, 'ds-decade')} option").all_text_contents() == ["1995–2004", "2005–2014"]
    tab.select_option(part(1, "ds-decade"), label="1995–2004")
    _settled(tab)
    assert _title(tab, 1).endswith("(World Ocean Atlas 2023, 1995–2004)") and tab.text_content(part(1, "when")) == "February"
    # the area of a map that is not every time's is said under it
    _dataset(tab, 1, "temperature", "cobe2")
    assert "The area held is not the same at every time." in tab.text_content(part(1, "said"))
    # one that nothing is held of has no map, and says how to have one
    tab.select_option(part(1, "ds-variable"), missing[1][0])
    tab.wait_for_function("(at) => document.querySelector(at).textContent === 'Nothing of this dataset is in the data store.'", arg=part(1, "plot-empty"))
    assert tab.locator(f"{part(1, 'plot-wrap')} [class^=bk]").count() == 0 and tab.is_hidden(part(1, "c-time"))
    assert tab.locator(f"{part(1, 'ds-held')} .btn").text_content() == "Expand" and tab.is_hidden(part(1, "error"))
    _dataset(tab, 1, "nitrate", "nsbc")
    _drawn(tab, 1)
    assert _title(tab, 1) == NSBC


def test_two_datasets_at_once_and_an_animation(page):
    tab, app = page
    ask_for_store(tab)
    _dataset(tab, 1, "nitrate", "woa23")
    tab.click("#vw-add")
    ask_for_store(tab, 2)
    _dataset(tab, 2, "temperature", "cobe2")
    assert [app.viewers[number].dataset for number in (1, 2)] == ["nitrate/woa23", "temperature/cobe2"]
    _drawn(tab, 2)
    assert sorted(_maps(tab)) == [1, 2]
    # an animation goes past the months that do not have the depth: April and May have the surface alone
    tab.select_option(part(1, "level"), "3")
    tab.select_option(part(1, "speed"), "fast")
    _settled(tab)
    seen = tab.evaluate("""async (at) => {
        const seen = [], box = document.querySelector(at);
        new MutationObserver(() => seen.push(box.textContent)).observe(box, { childList: true, characterData: true, subtree: true });
        document.querySelector(at.replace("when", "play")).click();
        // (past the last of them and round again)
        for (let wait = 0; wait < 150 && seen.length < 5; wait += 1) await new Promise((go) => setTimeout(go, 100));
        document.querySelector(at.replace("when", "play")).click();
        return seen;
    }""", part(1, "when"))
    assert set(seen) == {"January", "February", "March"} and tab.is_hidden(part(1, "plot-error"))
    # the second's is as it was
    assert tab.text_content(part(2, "when")).startswith("2000-01")


def test_back_brings_the_datasets_back(page):
    tab, app = page
    ask_for_store(tab)
    _dataset(tab, 1, "nitrate", "nsbc")
    tab.click("#back-open")
    tab.click("#menu-viewer")
    _drawn(tab, 1)
    assert tab.input_value(part(1, "ds-variable")) == "nitrate" and tab.input_value(part(1, "ds-source")) == "nsbc"


def test_a_dataset_in_another_tab(page, browser):
    tab, app = page
    ask_for_store(tab)
    _dataset(tab, 1, "nitrate", "nsbc")
    with tab.expect_popup() as opened:
        tab.click(part(1, "open-tab"))
    other = opened.value
    _drawn(other, 1)
    assert _title(other, 1) == NSBC and other.is_hidden("#mirror-closed")
    other.select_option(part(1, "ds-source"), "woa23")
    tab.wait_for_function("(at) => document.querySelector(at).value === 'woa23'", arg=part(1, "ds-source"))
    _drawn(tab, 1)
    assert _title(tab, 1) == "Nitrate concentration (World Ocean Atlas 2023)"
    other.close()


def test_with_no_data_store_it_says_where_to_set_one(browser, tmp_path):
    tab, app, problems = _window(browser, None, tmp_path)
    try:
        ask_for_store(tab)
        tab.wait_for_function("(at) => document.querySelector(at).textContent.includes('Preferences')", arg=part(1, "plot-empty"))
        assert tab.is_hidden(part(1, "ds-variable")) and tab.is_hidden(part(1, "plot-busy")) and problems == []
    finally:
        tab.close()
        app.close()


def test_the_map_has_what_was_added_when_it_ends(browser, tmp_path, started):  # noqa: F811
    folder = tmp_path / "mine"
    folder.mkdir()
    root = data_store.prepare(str(folder))
    made.cobe2(root, (2000,))
    tab, app, problems = _window(browser, folder, tmp_path)
    try:
        ask_for_store(tab)
        _drawn(tab, 1)
        assert app.viewers[1].dataset == "temperature/cobe2"
        for _ in range(4):
            tab.click(part(1, "next"))
        _settled(tab)
        tab.click(f"{part(1, 'ds-held')} .btn")
        tab.click("#sx-part")
        tab.fill("#sx-start", "2001")
        tab.fill("#sx-end", "2001")
        tab.click("#sx-start-job")
        tab.wait_for_selector(f"{part(1, 'ds-held')} .store__job[data-status='working']")
        assert json.loads(started[0][0].args[1])["years"] == [2001, 2001]
        # as the job would
        made.cobe2(root, (2001,))
        finish(app, app._store_jobs[0])
        tab.wait_for_function("(at) => document.querySelector(at).max === '23'", arg=part(1, "step"))
        _settled(tab)
        # at the time it was at
        assert tab.text_content(part(1, "when")).startswith("2000-05") and "2000–2001" in tab.inner_text(part(1, "ds-held"))
        assert problems == []
    finally:
        tab.close()
        app.close()


# ---- moving together ----

def _question(tab):
    """Whether the variables are the same: whether it is asked, and the answer there is."""
    return tab.evaluate("""() => {
        const row = document.getElementById("vw-same"), said = row.querySelector('[aria-pressed="true"]');
        return [!row.hidden && row.classList.contains("needs-answer"), said && said.textContent];
    }""")


def _together(tab, app, tmp_path, variable, recipe, **how):
    """A simulation of 1990 on in the first panel, and a dataset in the second."""
    _simulation(tab, app, run(tmp_path / "model", **how))
    tab.click("#vw-add")
    ask_for_store(tab, 2)
    _dataset(tab, 2, variable, recipe)
    _drawn(tab, 2)
    tab.locator("[data-panel='2']").dispatch_event("pointerdown")


def test_a_climatology_moves_with_a_simulation(page, tmp_path):
    tab, app = page
    _together(tab, app, tmp_path, "temperature", "woa23", units="K", offset=0)
    # it is asked first, in the red box of what must be answered, and nothing changes until it is
    tab.check("#vw-linked")
    assert _question(tab) == [True, None] and tab.is_hidden("#vw-link-views") and tab.is_visible(part(2, "dataset"))
    tab.click("#vw-same [data-same=yes]")
    _settled(tab)
    assert _question(tab) == [False, "Yes"] and sorted(_maps(tab)) == [1, 2]
    # the simulation leads, though the other was used last, and the dataset goes with it with nothing more asked
    assert tab.is_hidden("#vw-link-asks") and tab.input_value("#vw-link-list") == "1"
    assert _of(tab, 1).startswith("thetao · 2000-01") and _of(tab, 2) == "Temperature · January"
    for _ in range(13):
        tab.click("#vw-shared-side [data-vw=next]")
    _settled(tab)
    assert _of(tab, 1).startswith("thetao · 2001-02") and _of(tab, 2).startswith("Temperature · February")
    assert "matched with every year of model" in tab.text_content("#vw-read-notes") and "converted from °C to K" in tab.text_content("#vw-read-notes")
    # the values are in the simulation's units
    expected = made.value_at(0.5, 50.5, 2, year=2005) + 273.15
    _values(tab, 2, 0.5, 50.5, f"{float(f'{expected:.3g}'):g}")
    for view in ("difference", "swipe"):
        _link(tab, view)
        assert sorted(_maps(tab)) == ([0, 1, 2] if view == "difference" else [1, 2])
    assert tab.text_content("#vw-read-how") == "Each map is on its own grid. Nothing is regridded."
    _link(tab, "difference")
    assert "regridded" in tab.text_content("#vw-read-how") and tab.is_hidden("[data-diff=plot-empty]")


def test_the_dataset_is_picked_from_in_the_shared_column(page, tmp_path):
    tab, app = page
    _together(tab, app, tmp_path, "temperature", "woa23")
    _link(tab)
    _list(tab, tab.locator("#vw-link-list option").nth(1).text_content())
    assert tab.is_visible(f"#vw-shared-side {part(2, 'ds-variable').split(' ')[1]}") and tab.locator("#vw-shared-side [data-vw=search]:visible").count() == 0
    # another of its own variable goes on with the simulation; another variable is asked about again
    column = "#vw-shared-side [data-vw=dataset]:not([hidden])"
    tab.select_option(f"{column} [data-vw=ds-source]", "cobe2")
    tab.wait_for_function("() => document.querySelector(\"[data-panel='2'] .vw-panel__at\").textContent.includes('2000-01')")
    _settled(tab)
    assert _question(tab) == [False, "Yes"] and sorted(_maps(tab)) == [1, 2] and tab.is_checked("#vw-linked")
    tab.select_option(f"{column} [data-vw=ds-variable]", "nitrate")
    tab.wait_for_function("() => document.getElementById('vw-same').classList.contains('needs-answer')")
    _settled(tab)
    assert sorted(_maps(tab)) == [1] and tab.text_content(part(2, "plot-empty")) == "Say above whether the variables are the same."
    # one that nothing is held of stays in the column, to be expanded
    tab.select_option(f"{column} [data-vw=ds-variable]", "phosphate")
    tab.wait_for_function("(at) => document.querySelector(at).textContent === 'Nothing of this dataset is in the data store.'", arg=part(2, "plot-empty"))
    assert tab.is_checked("#vw-linked") and tab.locator(f"{column} .btn").text_content() == "Expand" and sorted(_maps(tab)) == [1]
    tab.uncheck("#vw-linked")
    _settled(tab)
    assert tab.is_visible(part(2, "ds-variable")) and tab.text_content(part(2, "plot-empty")) == "Nothing of this dataset is in the data store."


def test_variables_that_are_not_the_same_have_units_and_colours_each(page, tmp_path):
    tab, app = page
    _together(tab, app, tmp_path, "nitrate", "nsbc")
    apart = {number: one["clim"] for number, one in _maps(tab).items()}
    _link(tab, same=False)
    assert _question(tab) == [False, "No"] and tab.is_hidden("#vw-link-views") and tab.is_hidden("#vw-link-asks")
    # the maps are of one place, but are not on one scale, nor subtracted
    found = _maps(tab)
    assert sorted(found) == [1, 2] and found[1]["range"] == found[2]["range"] and found[1]["clim"] != found[2]["clim"]
    assert found[2]["clim"] == pytest.approx(apart[2], rel=0.1)
    assert _of(tab, 1).startswith("thetao (°C) · 2000-01") and _of(tab, 2).startswith("Nitrate concentration (mmol m⁻³) · January")
    assert tab.text_content("#vw-read-how") == "Each map is on its own grid, with its own units and colours."
    _values(tab, 1, 0.5, 50.5, "mmol")
    assert "°C" in tab.text_content("#vw-read-values")
    # a click has a small plot for each, and no way to put them on one
    _at(tab, 1, 0.5, 50.5)
    assert tab.text_content("#spot-title") == "Potential temperature and Nitrate concentration"
    for kind in ("series", "monthyear"):
        tab.click(f"#spot-choices [data-kind={kind}]")
        _read(tab)
        assert sorted(_plotted(tab)["axes"]) == ["panel 1", "panel 2"] and tab.is_hidden("#spot-panels") and tab.is_hidden("#spot-scale")
        tab.click("#spot-close")
    tab.keyboard.press("Escape")
    # the colours are those of the one listed
    _list(tab, tab.locator("#vw-link-list option").nth(1).text_content())
    tab.locator("#vw-shared-side [data-vw=scale-fixed]:visible").click()
    tab.locator("#vw-shared-side [data-vw=vmin]:visible").fill("0")
    tab.locator("#vw-shared-side [data-vw=vmax]:visible").fill("50")
    tab.wait_for_timeout(700)
    _settled(tab)
    now = _maps(tab)
    assert now[2]["clim"] == [0, 50] and now[1]["clim"] == found[1]["clim"]
    # the time is every map's
    tab.click("#vw-shared-side [data-vw=next]")
    _settled(tab)
    assert _of(tab, 1).startswith("thetao (°C) · 2000-02") and "February" in _of(tab, 2)
    # and an answer can be changed
    tab.click("#vw-same [data-same=yes]")
    _settled(tab)
    assert tab.is_visible("#vw-link-views") and _question(tab) == [False, "Yes"]
    tab.uncheck("#vw-linked")
    _settled(tab)
    for number in (1, 2):
        assert tab.locator(f"{part(number, 'side-body')} > [data-vw]").evaluate_all("(all) => all.map((one) => one.dataset.vw)") == ["picker", "chosen", "when-box", "streams", "controls"]


def test_two_datasets_move_together(page):
    tab, app = page
    ask_for_store(tab)
    _dataset(tab, 1, "temperature", "cobe2")
    tab.click("#vw-add")
    ask_for_store(tab, 2)
    _dataset(tab, 2, "temperature", "woa23")
    _drawn(tab, 2)
    _link(tab, "difference")
    assert sorted(_maps(tab)) == [0, 1, 2] and "regridded" in tab.text_content("#vw-read-how")
    # the one with several years steers the time
    assert _of(tab, 1).startswith("Temperature · 2000-01") and _of(tab, 2).startswith("Temperature · January")


def test_a_dataset_is_added_to_maps_that_move_together(page, tmp_path):
    tab, app = page
    _simulation(tab, app, run(tmp_path / "one"))
    add_files(tab, 2)
    tab.click("#vw-setup-back")
    _simulation(tab, app, run(tmp_path / "two", offset=1), number=2)
    _link(tab)
    tab.click("#vw-add")
    ask_for_store(tab, 3)
    # its lists are in the column, as its own is out of sight
    tab.wait_for_selector("#vw-shared-side [data-vw=ds-variable]", state="visible")
    tab.select_option("#vw-shared-side [data-vw=dataset]:not([hidden]) [data-vw=ds-variable]", "temperature")
    tab.select_option("#vw-shared-side [data-vw=dataset]:not([hidden]) [data-vw=ds-source]", "woa23")
    tab.wait_for_function("() => document.getElementById('vw-same').classList.contains('needs-answer')")
    tab.click("#vw-same [data-same=yes]")
    _settled(tab)
    assert sorted(_maps(tab)) == [1, 2, 3] and _of(tab, 3).startswith("Temperature · January")
    # closing it leaves the others as they were
    tab.click(part(3, "remove"))
    tab.wait_for_selector("[data-panel='3']", state="detached")
    _settled(tab)
    assert sorted(_maps(tab)) == [1, 2] and _question(tab) == [False, "Yes"]
