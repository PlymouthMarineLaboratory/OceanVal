"""The report's page of the map of point matchups (oceanval.matchup_map): what
there is at each location and in each month, what is written for the page's
script (read back here on its own and compared with the csv), the page itself in
a browser, opened from disk as a report is, and where the report's builder puts it.

tests/test_stratification_report.py checks the page in a report validate() made."""

import base64
import copy
import json
import os
import re
import zipfile

import dill
import nbformat
import numpy as np
import pandas as pd
import pytest

import oceanval
from oceanval import matchup_map
from oceanval.matchup_map import ALL_MONTHS, PROFILE, SERIES, VALUE


# ---- the matchups of the tests ----


def profiles():
    """A matchup through the water column: a station with profiles at three times (two of them in March), one with a
    profile once, one sampled twice at one depth, and one with a single value."""
    rows = []
    for year, month, day, warm in ((2001, 3, 4, 0.0), (2002, 3, 9, 1.0), (2002, 7, 1, 5.0)):
        for depth in (0.5, 10.0, 50.0):
            rows.append((-4.2, 50.25, year, month, day, depth, 10 + warm - depth / 25, 9 + warm - depth / 50))
    for depth in (1.0, 20.0):
        rows.append((-3.0, 50.0, 2001, 7, 2, depth, 15.0, 14.0))
    rows += [(-2.0, 49.5, 2001, 3, 1, 2.0, 8.0, 8.5), (-2.0, 49.5, 2001, 7, 1, 3.0, 14.0, 14.5)]
    rows.append((-1.0, 50.5, 2002, 3, 30, 5.0, 7.25, 8.0))
    return pd.DataFrame(rows, columns=["lon", "lat", "year", "month", "day", "depth", "model", "observation"])


def surface():
    """A surface matchup by month: one place in two months, one in one."""
    return pd.DataFrame({
        "lon": [-4.0, -4.0, 2.0], "lat": [50.0, 50.0, 55.0], "year": [2001, 2001, 2001], "month": [2, 8, 8],
        "model": [6.0, 0.5, 1.5], "observation": [5.0, 0.25, 2.0],
    })


def saved(folder, df, variable="temperature", source="ICES", layer="all", unit="degC"):
    """df as matchup() saves a point matchup, and what save_config takes of it."""
    name = os.path.join(folder, "point", layer, variable, source, f"{source}_{layer}_{variable}.csv")
    os.makedirs(os.path.dirname(name))
    df.to_csv(name, index=False)
    definitions = {variable: copy.deepcopy(DEFINITION)}
    definitions[variable].update(model_unit=unit, short_title=variable.title(), long_name=variable)
    with open(name.replace(".csv", "_definitions.pkl"), "wb") as file:
        dill.dump({variable: _Definition(**definitions[variable])}, file)
    return {"path": name, "variable": variable, "source": source, "layer": layer}


DEFINITION = {}


class _Definition:
    def __init__(self, **values):
        self.__dict__.update(values)


def script(folder, name):
    """The arguments of a data file's call, read with nothing of matchup_map's."""
    text = (folder / f"{name}.js").read_text(encoding="utf-8")
    match = re.fullmatch(r"OceanValMap\.(\w+)\((.*)\);\n", text, re.S)
    return match.group(1), json.loads(f"[{match.group(2)}]")


def numbers(text, kind):
    return np.frombuffer(base64.b64decode(text), dtype=kind)


# ---- what there is at each location ----


def test_each_location_is_a_profile_a_series_or_a_value():
    prepared = matchup_map.prepare(profiles())
    seen = matchup_map.views(prepared)[ALL_MONTHS]
    # by longitude
    assert prepared.locations.lon.tolist() == [-4.2, -3.0, -2.0, -1.0]
    assert seen.kind.tolist() == [PROFILE, PROFILE, SERIES, VALUE]
    assert seen.depths.tolist() == [3, 2, 2, 1]
    assert seen.times.tolist() == [3, 1, 2, 1]
    df = profiles()
    expected = (df.model - df.observation).groupby(df.lon).mean()
    np.testing.assert_allclose(seen.bias, expected)


def test_each_month_has_only_its_own_matchups():
    seen = matchup_map.views(matchup_map.prepare(profiles()))
    assert list(seen) == [ALL_MONTHS, 3, 7]
    # March, of both years: the profiles of 2001 and 2002, and one value where there are two over the year
    assert seen[3].location.tolist() == [0, 2, 3]
    assert seen[3].kind.tolist() == [PROFILE, VALUE, VALUE]
    assert seen[3].times.tolist() == [2, 1, 1]
    df = profiles().query("month == 3")
    np.testing.assert_allclose(seen[3].bias, (df.model - df.observation).groupby(df.lon).mean())
    assert seen[7].location.tolist() == [0, 1, 2]
    assert sum(seen[month]["count"].sum() for month in (3, 7)) == len(profiles())


def test_one_month_has_no_months_to_choose():
    assert list(matchup_map.views(matchup_map.prepare(profiles().query("month == 7")))) == [ALL_MONTHS]
    assert list(matchup_map.views(matchup_map.prepare(profiles().drop(columns=["month", "day"])))) == [ALL_MONTHS]


def test_a_station_is_not_split_by_the_last_digits():
    df = pd.DataFrame({
        "lon": [-4.20000001, -4.2, -4.2], "lat": [50.25, 50.25000002, 50.25], "month": [1, 1, 2],
        "model": [1.0, 3.0, 5.0], "observation": [1.0, 1.0, 1.0],
    })
    prepared = matchup_map.prepare(df)
    assert len(prepared.locations) == 1
    # two values at one time and place are one, their mean
    assert prepared.rows.model.tolist() == [2.0, 5.0]


@pytest.mark.parametrize("columns, labels, axis", [
    (["year", "month", "day"], ["3 March 2001", "30 February 2002"], "dates"),
    (["year", "month"], ["March 2001", "February 2002"], "dates"),
    (["year"], ["2001", "2002"], "dates"),
    (["month", "day"], ["30 February", "3 March"], "months"),
    (["month"], ["February", "March"], "months"),
    ([], [""], "numbers"),
])
def test_times_in_words(columns, labels, axis):
    df = pd.DataFrame({"lon": 1.0, "lat": 2.0, "year": [2001, 2002], "month": [3, 2], "day": [3, 30], "model": 1.0,
                       "observation": 1.0})
    prepared = matchup_map.prepare(df.loc[:, ["lon", "lat", *columns, "model", "observation"]])
    assert prepared.times.label.tolist() == labels
    assert prepared.axis == axis
    assert prepared.times.x.is_monotonic_increasing
    if columns == ["year", "month"]:
        assert pd.to_datetime(prepared.times.x, unit="ms").dt.strftime("%Y-%m-%d").tolist() == ["2001-03-01", "2002-02-01"]


def test_rows_are_split_between_locations_never_within_one():
    files, starts = matchup_map.split([4, 4, 4, 30, 2, 2], most=10)
    assert files.tolist() == [0, 0, 1, 2, 3, 3]
    assert starts.tolist() == [0, 4, 0, 0, 0, 2]


# ---- what is written ----


def test_the_data_written_are_those_of_the_csv(tmp_path):
    matchup = saved(tmp_path, profiles())
    folder = tmp_path / "data"
    folder.mkdir()
    entry = matchup_map.write_matchup(str(folder), 1, matchup, most=4)
    assert (entry["id"], entry["label"], entry["source"]) == ("m01", "Temperature", "ICES")
    function, (key, index) = script(folder, "m01")
    assert (function, key) == ("index", "m01")
    assert index["units"] == "°C" and index["hasDepth"] and index["profile"] and index["series"]
    assert index["views"]["0"]["about"] == "4 locations, 14 matchups, 2001 to 2002"
    assert index["views"]["7"]["about"] == "3 locations, 6 matchups, 2001 to 2002"
    lon, lat = numbers(index["lon"], "<f8"), numbers(index["lat"], "<f8")
    file, start, count = (numbers(index[x], "<i4") for x in ("file", "start", "count"))
    # more rows than a file has room for, but every location in one
    assert file.max() >= 2 and not (folder / f"m01_{file.max() + 1:04d}.js").exists()
    found = []
    for i in range(len(lon)):
        function, (key, number, rows) = script(folder, f"m01_{file[i]:04d}")
        assert (function, key, number) == ("rows", "m01", file[i])
        part = slice(start[i], start[i] + count[i])
        for time, depth, model, observation in zip(
            numbers(rows["time"], "<i4")[part], *(numbers(rows[x], "<f4")[part] for x in ("depth", "model", "observation"))
        ):
            found.append((lon[i], lat[i], index["times"]["label"][time], depth, model, observation))
    df = pd.read_csv(matchup["path"])
    when = pd.to_datetime(df[["year", "month", "day"]])
    expected = sorted(zip(df.lon, df.lat, [f"{x.day} {x:%B} {x.year}" for x in when], df.depth, df.model, df.observation))
    assert len(found) == len(expected)
    for one, other in zip(sorted(found), expected):
        assert one[2] == other[2]
        np.testing.assert_allclose([*one[:2], *one[3:]], [*other[:2], *other[3:]], rtol=1e-6)


def test_only_what_is_in_the_reports_limits(tmp_path):
    matchup = saved(tmp_path, profiles())
    folder = tmp_path / "data"
    folder.mkdir()
    matchup_map.write_matchup(str(folder), 1, matchup, lon_lim=[-3.0, 0.0], lat_lim=[49.0, 50.0])
    _, (_, index) = script(folder, "m01")
    assert numbers(index["lon"], "<f8").tolist() == [-3.0, -2.0]
    assert matchup_map.write_matchup(str(folder), 2, matchup, lon_lim=[100, 120]) is None


def test_a_unit_that_is_none_is_not_written(tmp_path):
    matchup = saved(tmp_path, surface(), "salinity", layer="surface", unit="1")
    folder = tmp_path / "data"
    folder.mkdir()
    matchup_map.write_matchup(str(folder), 1, matchup)
    _, (_, index) = script(folder, "m01")
    assert index["units"] == "" and not index["hasDepth"] and index["profile"] is None
    assert index["views"]["0"]["about"] == "2 locations, 3 matchups at the surface, 2001"


# ---- the page in a report ----


@pytest.fixture
def book(tmp_path):
    """A report's folder with two notebooks and three point matchups, and nothing built."""
    book = tmp_path / "oceanval_report"
    (book / "notebooks").mkdir(parents=True)
    for stem, title in (("001_ICES_all_temperature", "Temperature"), ("002_summary", "Summary")):
        nbformat.write(nbformat.v4.new_notebook(cells=[nbformat.v4.new_markdown_cell(f"# {title}")]),
                       book / "notebooks" / f"{stem}.ipynb")
    (book / "oceanval_wordmark.svg").write_text("<svg/>")
    (book / "_toc.yml").write_text(
        "parts:\n- caption: Summaries\n  chapters:\n  - file: notebooks/002_summary.ipynb\n"
        "- caption: Temperature\n  chapters:\n  - file: notebooks/001_ICES_all_temperature.ipynb\n"
    )
    folder = tmp_path / "oceanval_matchups"
    matchup_map.save_config(str(book), [
        saved(folder, profiles()),
        saved(folder, surface(), "nitrate", "GLODAPv3", "surface", "mmol/m3"),
        saved(folder, surface(), "temperature", "ICES", "surface"),
    ], None, None)
    return book


@pytest.fixture
def build(book, monkeypatch):
    """Builds the report of book as validate() and rebuild() do, but for running its notebooks."""
    def to_html(notebooks, html_dir, log=None):
        os.makedirs(html_dir, exist_ok=True)
        for notebook in notebooks:
            stem = os.path.splitext(os.path.basename(notebook))[0]
            with open(os.path.join(html_dir, f"{stem}.html"), "w") as file:
                file.write("<html><head><title>x</title></head><body><main><p>A page</p></main></body></html>")

    monkeypatch.setattr(oceanval, "_execute_notebooks", lambda notebooks, log=None: None)
    monkeypatch.setattr(oceanval, "_notebooks_to_html", to_html)

    def run(**options):
        oceanval._build_book(str(book), **options)
        return book / "_build" / "html" / "notebooks"

    return run


def test_every_page_links_to_the_map_in_a_section_after_the_summaries(build):
    pages = build()
    names = sorted(x.name for x in pages.glob("*.html"))
    assert names == ["001_ICES_all_temperature.html", "002_summary.html", "matchup_map.html"]
    for name in names:
        text = (pages / name).read_text()
        links = re.findall(r'<li><a href="([^"]+)">([^<]+)</a>', text)
        assert links == [("002_summary.html", "Summary"), ("matchup_map.html", "Map of point matchups"),
                         ("001_ICES_all_temperature.html", "Temperature")]
        assert re.findall(r"<section><h2>([^<]+)</h2>", text) == ["Summaries", "Interactive maps", "Temperature"]
        assert '<h2>Interactive maps</h2><ul><li><a href="matchup_map.html">Map of point matchups</a></li></ul>' in text
    # the same source at two layers is told apart, and one is not
    page = (pages / "matchup_map.html").read_text()
    assert re.findall(r'aria-pressed="false">([^<]+)</button>', page) == [
        "Nitrate (GLODAPv3)", "Temperature (ICES, all depths)", "Temperature (ICES, surface)",
    ]
    # nothing from elsewhere
    assert not re.findall(r'(?:src|href)="https?://(?!PlymouthMarineLaboratory)', page)


def test_rebuilding_the_report_makes_the_map_again(build, book):
    pages = build()
    old = pages / "matchup_map_data" / "m99.js"
    old.write_text("")
    (pages / "matchup_map.html").write_text("")
    build()
    assert "Map of point matchups" in (pages / "matchup_map.html").read_text()
    assert not old.exists()


def test_a_report_with_no_point_matchups_has_no_map(build, book):
    os.remove(book / matchup_map.CONFIG)
    matchup_map.save_config(str(book), [])
    pages = build()
    assert not (pages / "matchup_map.html").exists() and not (pages / "matchup_map_data").exists()
    assert "matchup_map" not in (pages / "002_summary.html").read_text()


def test_the_report_is_built_without_a_map_that_fails(build, monkeypatch):
    def fail(*_):
        raise ValueError("no such column")

    monkeypatch.setattr(matchup_map, "write", fail)
    with pytest.warns(UserWarning, match="no map of the point matchups.*no such column"):
        pages = build()
    assert "matchup_map" not in (pages / "002_summary.html").read_text()


def test_the_pdf_and_word_files_do_not_have_the_map(build, monkeypatch):
    jobs = []
    monkeypatch.setattr(oceanval, "_render_offline_report_pdfs", jobs.extend)
    monkeypatch.setattr(oceanval, "_render_offline_report_word", lambda documents, path: jobs.extend(documents))
    pages = build(pdf=True, word=True)
    # two pages and the report they make, of each
    assert len(jobs) == 6
    assert not any("matchup" in str(part) for job in jobs for part in job[:2])
    assert (pages / "matchup_map.html").exists()


def test_the_zip_has_the_maps_data(build, book, tmp_path):
    pages = build()
    oceanval._zip_offline_report(str(book / "_build" / "html"), str(tmp_path / "report.zip"))
    names = zipfile.ZipFile(tmp_path / "report.zip").namelist()
    there = {os.path.join("oceanval_report", os.path.relpath(os.path.join(folder, name), pages))
             for folder, _, files in os.walk(pages) for name in files}
    assert set(names) == there and len(names) == len(there)
    assert "oceanval_report/matchup_map_data/bokeh.min.js" in names


# ---- in a browser ----


@pytest.fixture
def opened(browser, build):
    """The page, opened from disk, with what went wrong in it: checked at the end."""
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    page.set_default_timeout(10000)
    problems = []
    page.on("pageerror", lambda error: problems.append(str(error)))
    page.on("console", lambda message: problems.append(message.text) if message.type in ("error", "warning") else None)
    page.goto(f"file://{build()}/matchup_map.html")
    yield page
    page.close()
    assert problems == []


def ready(page, matchup):
    page.wait_for_function("id => OceanValMap.state().ready && OceanValMap.state().shown === id", arg=matchup)


def state(page):
    return page.evaluate("OceanValMap.state()")


def click(page, i):
    """Click the i-th location of those on the map, by its longitude."""
    page.mouse.click(*page.evaluate("i => OceanValMap.where(i)", i))


def pop_out(page):
    page.wait_for_function("OceanValMap.state().drawn && OceanValMap.state().drawn.model.length")
    return state(page)["drawn"]


def test_a_profile_is_stepped_through_its_times(opened):
    page = opened
    ready(page, "m01")
    page.get_by_role("button", name="Temperature (ICES, all depths)").click()
    ready(page, "m02")
    assert state(page)["kinds"] == [PROFILE, PROFILE, SERIES, VALUE]
    click(page, 0)
    drawn = pop_out(page)
    df = profiles().query("lon == -4.2")
    first = df.query("year == 2001")
    np.testing.assert_allclose(drawn["depth"], first.depth)
    np.testing.assert_allclose(drawn["model"], first.model, rtol=1e-6)
    np.testing.assert_allclose(drawn["observation"], first.observation, rtol=1e-6)
    assert page.inner_text("#ov-map-dialog-title") == "Temperature, 50.25°N, 4.2°W"
    assert page.inner_text("#ov-map-count") == "1 of 3"
    assert page.locator("#ov-map-times option").all_inner_texts() == ["4 March 2001", "9 March 2002", "1 July 2002"]
    assert page.is_disabled("#ov-map-prev")
    # the tooltips' words, of the map's first location and the profile's second depth
    assert [page.evaluate("what => OceanValMap.about(0, what)", x) for x in ("place", "bias", "counts", "click")] == [
        "50.25°N, 4.2°W", "0.5967 °C", "3 depths, 3 times", "values against depth"]
    assert [page.evaluate("what => OceanValMap.row(1, what)", x) for x in ("depth", "observation", "model")] == [
        "10 m", "8.8 °C", "9.6 °C"]
    # by the arrow, the key and the list, stopping at the last
    page.click("#ov-map-next")
    assert page.inner_text("#ov-map-dialog-when") == "9 March 2002"
    page.keyboard.press("ArrowRight")
    page.keyboard.press("ArrowRight")
    assert page.inner_text("#ov-map-count") == "3 of 3" and page.is_disabled("#ov-map-next")
    np.testing.assert_allclose(state(page)["drawn"]["model"], df.query("month == 7").model, rtol=1e-6)
    page.select_option("#ov-map-times", "0")
    np.testing.assert_allclose(state(page)["drawn"]["model"], first.model, rtol=1e-6)
    page.keyboard.press("Escape")
    assert page.is_hidden("#ov-map-dialog")
    # a profile at one time has nowhere to go
    click(page, 1)
    pop_out(page)
    assert page.is_hidden("#ov-map-time") and page.is_hidden("#ov-map-next")


def test_a_series_pops_out_and_a_single_value_is_written(opened):
    page = opened
    ready(page, "m01")
    # by variable: nitrate at the surface comes first
    assert state(page)["kinds"] == [SERIES, VALUE]
    click(page, 1)
    page.wait_for_selector("#ov-map-values dd")
    assert page.is_hidden("#ov-map-dialog")
    values = page.inner_text("#ov-map-values").split("\n")
    assert [x for x in values if x] == [
        "Nitrate concentration", "Location", "55°N, 2°E", "Date", "August 2001", "Model", "1.5 mmol m⁻³",
        "Observation", "2 mmol m⁻³", "Bias", "−0.5 mmol m⁻³",
    ]
    # below the map, from its left edge, and in the window without scrolling
    chart, below = page.locator("#ov-map-figure").bounding_box(), page.locator("#ov-map-values").bounding_box()
    assert below["y"] >= chart["y"] + chart["height"] and below["x"] == pytest.approx(chart["x"], abs=1)
    assert page.evaluate("window.scrollY") == 0 and below["y"] + below["height"] <= 900
    # at once after the last click, which Bokeh takes for a double one
    click(page, 0)
    assert pop_out(page)["model"] == [6.0, 0.5]
    assert page.inner_text("#ov-map-dialog-when") == "February 2001 to August 2001"
    assert page.is_hidden("#ov-map-time")
    page.click("#ov-map-close")
    assert page.is_hidden("#ov-map-dialog")


def test_a_double_click_leaves_the_pop_out_open(opened):
    page = opened
    ready(page, "m01")
    page.mouse.dblclick(*page.evaluate("OceanValMap.where(0)"))
    pop_out(page)
    page.wait_for_timeout(400)
    assert page.is_visible("#ov-map-dialog")


def test_the_month_is_chosen_for_each_matchup(opened):
    page = opened
    ready(page, "m01")
    assert page.locator("#ov-map-months option").all_inner_texts() == ["All months", "February", "August"]
    page.select_option("#ov-map-months", "8")
    # August alone: the place of two months now has one value, which is written
    assert state(page)["kinds"] == [VALUE, VALUE]
    assert page.inner_text("#ov-map-about") == "2 locations, 2 matchups at the surface, 2001"
    click(page, 0)
    page.wait_for_selector("#ov-map-values dd")
    assert "August 2001" in page.inner_text("#ov-map-values") and page.is_hidden("#ov-map-dialog")
    # another matchup starts at all of its own months
    page.get_by_role("button", name="Temperature (ICES, all depths)").click()
    ready(page, "m02")
    assert page.locator("#ov-map-months option").all_inner_texts() == ["All months", "March", "July"]
    assert page.input_value("#ov-map-months") == "0"
    page.select_option("#ov-map-months", "3")
    assert state(page)["locations"] == 3
    click(page, 0)
    pop_out(page)
    # only March's times, of both years
    assert page.locator("#ov-map-times option").all_inner_texts() == ["4 March 2001", "9 March 2002"]
    page.keyboard.press("Escape")
    # and the first keeps the month it had
    page.get_by_role("button", name="Nitrate (GLODAPv3)").click()
    ready(page, "m01")
    assert page.input_value("#ov-map-months") == "8" and state(page)["month"] == "8"


# whether the colour bar is 80% as tall as the map, and a kilometre as long up it as across it
RIGHT = """() => {
    const view = Bokeh.documents[Bokeh.documents.length - 1], figure = view.roots()[0], x = figure.x_range, y = figure.y_range;
    const middle = (y.start + y.end) / 2 * Math.PI / 180;
    const across = figure.inner_width / (x.end - x.start) / Math.cos(middle), up = figure.inner_height / (y.end - y.start);
    return Math.abs(view.get_model_by_name("mm-bar").height - 0.8 * figure.inner_height) <= 1 && Math.abs(across / up - 1) < 0.01;
}"""


def longitudes(page):
    return page.evaluate("""() => {
        const x = Bokeh.documents[Bokeh.documents.length - 1].roots()[0].x_range; return [x.start, x.end]; }""")


def test_the_map_keeps_its_proportions_and_its_zoom_as_the_window_changes(opened):
    page = opened
    ready(page, "m01")
    page.wait_for_function(RIGHT)
    page.set_viewport_size({"width": 1000, "height": 700})
    page.wait_for_timeout(300)
    page.wait_for_function(RIGHT)
    # all of the locations still
    west, east = longitudes(page)
    assert west < -4 and east > 2
    # zoomed in, and the window changed again: still zoomed in
    page.mouse.move(*page.evaluate("OceanValMap.where(1)"))
    page.mouse.wheel(0, -400)
    page.wait_for_function("width => { const x = Bokeh.documents[Bokeh.documents.length - 1].roots()[0].x_range;"
                           " return x.end - x.start < 0.9 * width; }", arg=east - west)
    zoomed = longitudes(page)
    page.set_viewport_size({"width": 1300, "height": 800})
    page.wait_for_timeout(300)
    page.wait_for_function(RIGHT)
    assert longitudes(page) == pytest.approx(zoomed)


# keeps every text drawn on a canvas, with how far across the canvas it is
RECORD = """(() => {
    window.written = [];
    const draw = CanvasRenderingContext2D.prototype.fillText;
    CanvasRenderingContext2D.prototype.fillText = function (text, x, y) {
        const at = this.getTransform();
        window.written.push([text, (at.a * x + at.c * y + at.e) / window.devicePixelRatio]);
        return draw.apply(this, arguments);
    };
})();"""


@pytest.fixture
def world(browser, build, book, tmp_path):
    """The page of one matchup, with locations all over the world, in a window wider than a map of the world: the texts
    drawn on it, each with how far across it is, and where the map ends."""
    df = pd.DataFrame({
        "lon": [-179.0, -30.0, 60.0, 179.0], "lat": [-70.0, 20.0, 0.0, 80.0], "month": 6,
        "model": [1.0, 2.0, 3.0, 4.0], "observation": [2.0, 2.0, 2.5, 3.0],
    })
    matchup_map.save_config(str(book), [saved(tmp_path / "world", df, "nitrate", "GLODAPv3", "surface", "mmol/m3")])
    page = browser.new_page(viewport={"width": 2080, "height": 900})
    page.set_default_timeout(10000)
    page.add_init_script(RECORD)
    page.goto(f"file://{build()}/matchup_map.html")
    ready(page, "m01")
    page.wait_for_function(RIGHT)
    # drawn once more, now that everything has its place
    page.evaluate("window.written = []")
    page.set_viewport_size({"width": 2100, "height": 900})
    page.wait_for_function("window.written.length > 0")
    page.wait_for_timeout(300)
    page.wait_for_function(RIGHT)
    end = page.evaluate("""() => {
        const figure = Bokeh.documents[Bokeh.documents.length - 1].roots()[0], x = figure.x_range;
        const lon = figure.document.get_model_by_name("mm-locations").data.lon[0];
        return OceanValMap.where(0)[0] - document.getElementById("ov-map-figure").getBoundingClientRect().left
            + (x.end - lon) / (x.end - x.start) * figure.inner_width; }""")
    yield {"written": page.evaluate("window.written"), "end": end, "longitudes": longitudes(page)}
    page.close()


def test_right_of_the_map_are_only_the_colour_bars_numbers_and_title(world):
    right = {text for text, across in world["written"] if across > world["end"]}
    assert "Model bias (mmol m⁻³)" in right
    numbers = [float(text.replace("−", "-")) for text in right - {"Model bias (mmol m⁻³)"}]
    # the biases are -1 to 1: no latitudes, which Safari shows even at a text size of 0
    assert len(numbers) > 2 and max(map(abs, numbers)) <= 1.5


def test_no_longitude_or_latitude_is_beyond_the_world(world):
    west, east = world["longitudes"]
    assert west < -200 and east > 200
    labels = [re.fullmatch(r"([\d.]+)°([NSEW]?)", text) for text, across in world["written"] if "°" in text]
    assert {"100°W", "0°", "100°E"} <= {x.group(0) for x in labels}
    for label in labels:
        assert float(label.group(1)) <= (90 if label.group(2) in ("N", "S") else 180), label.group(0)


def test_a_page_whose_data_did_not_come_along_says_so(browser, build, tmp_path):
    alone = tmp_path / "alone"
    alone.mkdir()
    pages = build()
    (alone / "matchup_map.html").write_text((pages / "matchup_map.html").read_text())
    page = browser.new_page()
    page.goto(f"file://{alone}/matchup_map.html")
    page.wait_for_selector("#ov-map-busy.is-problem")
    assert "The folder matchup_map_data must be beside this page" in page.inner_text("#ov-map-busy")
    page.close()
