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
    assert index["where"] == ""
    # each location's first and last year
    assert numbers(index["views"]["0"]["first"], "<i4").tolist() == [2001, 2001, 2001, 2002]
    assert numbers(index["views"]["0"]["last"], "<i4").tolist() == [2002, 2001, 2001, 2002]
    assert numbers(index["views"]["7"]["first"], "<i4").tolist() == [2002, 2001, 2001]
    assert numbers(index["views"]["7"]["rows"], "<i4").tolist() == [3, 2, 1]
    assert numbers(index["views"]["7"]["n"], "<i4").tolist() == [3, 2, 1]
    # which depths, by location: the three of the first station, the two of the second, and one
    assert len(numbers(index["views"]["7"]["levels"], "<i4")) == numbers(index["views"]["7"]["depths"], "<i4").sum() == 6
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
    # a bias has one scale of colours
    assert "scales" not in index and json.dumps(index["map"]).count('"ColorBar"') == 1
    assert index["where"] == " at the surface" and "levels" not in index["views"]["0"]


@pytest.mark.parametrize("depths, where", [
    ((10.0, 20.0), " from 10 to 20 m"), ((None, 5.0), " down to 5 m"), ((5.0, None), " from 5 m down"),
    ((50.0, 50.0), " at 50 m"), ((None, None), ""),
])
def test_a_map_between_two_depths_is_of_the_mean_bias_there(tmp_path, depths, where):
    df = profiles()
    df.loc[0, "model"] = np.nan
    matchup, folder = saved(tmp_path, df), tmp_path / "data"
    folder.mkdir()
    matchup_map.write_matchup(str(folder), 1, matchup, depths=depths)
    _, (_, index) = script(folder, "m01")
    low, high = (-np.inf if depths[0] is None else depths[0]), (np.inf if depths[1] is None else depths[1])
    valued = df.dropna()
    inside = valued[(valued.depth >= low) & (valued.depth <= high)]
    expected = inside.assign(bias=inside.model - inside.observation).groupby(["lon", "lat"]).bias.agg(["mean", "size"])
    view = index["views"]["0"]
    at = numbers(view["location"], "<i4")
    places = list(zip(numbers(index["lon"], "<f8")[at], numbers(index["lat"], "<f8")[at]))
    assert places == list(expected.index) and index["where"] == where
    np.testing.assert_allclose(numbers(view["bias"], "<f4"), expected["mean"], rtol=1e-5)
    assert numbers(view["rows"], "<i4").tolist() == expected["size"].tolist()
    # a click has every depth of the casts that have a value there
    keys = ["lon", "lat", "year", "month", "day"]
    assert numbers(index["count"], "<i4").sum() == len(valued.merge(inside[keys].drop_duplicates(), on=keys))
    # and the rows saved are those of the colours
    pd.testing.assert_frame_equal(matchup_map.selected(matchup["path"], depths=depths), inside, check_dtype=False)


def test_the_map_is_as_wide_whatever_the_depths(tmp_path):
    matchup, folder = saved(tmp_path, profiles()), tmp_path / "data"
    folder.mkdir()
    shown = []
    for number, depths in enumerate((None, (50.0, 50.0)), 1):
        matchup_map.write_matchup(str(folder), number, matchup, depths=depths)
        _, (_, index) = script(folder, f"m{number:02d}")
        shown.append(index["aspect"])
    assert shown[0] == shown[1]
    assert matchup_map.write_matchup(str(folder), 3, matchup, depths=(60.0, 70.0)) is None


# ---- the rows selected on a map ----


def test_the_rows_selected_are_those_of_the_months_and_the_area(tmp_path):
    df = profiles()
    df.loc[0, "model"] = np.nan  # not on the map, so not saved
    path = str(tmp_path / "matchup.csv")
    df.to_csv(path, index=False)
    pd.testing.assert_frame_equal(matchup_map.selected(path), df.iloc[1:], check_dtype=False)
    some = matchup_map.selected(path, months=[7], lon_lim=[-4.2, -3.0], lat_lim=[50.0, 50.25])
    pd.testing.assert_frame_equal(some, df.iloc[1:].query("month == 7 and lon <= -3"), check_dtype=False)
    assert len(some) == 5 and matchup_map.selected(path, months=[]).empty
    assert matchup_map.selected(path, lon_lim=[100, 120]).empty


def test_the_area_is_compared_with_the_places_the_map_draws(tmp_path):
    path = str(tmp_path / "matchup.csv")
    pd.DataFrame({"lon": [-4.20000001], "lat": [50.25000002], "model": [1.0], "observation": [1.0]}).to_csv(path, index=False)
    assert len(matchup_map.selected(path, lon_lim=[-4.2, -4.2], lat_lim=[50.25, 50.25])) == 1
    # a matchup with no months has none to leave out
    assert len(matchup_map.selected(path, months=[1])) == 1


def test_the_measures_of_stratification_are_selected_as_they_are(tmp_path):
    path = str(tmp_path / "stratification.csv")
    measures = pd.DataFrame(
        [(-4.0, 50.0, 2001, 3, 1, "dt", 1.0, 2.0), (-4.0, 50.0, 2001, 3, 1, "mld", 20.0, 30.0),
         (-4.0, 50.0, 2001, 7, 1, "dt", 3.0, 4.0), (2.0, 55.0, 2001, 3, 1, "dt", 5.0, 6.0)],
        columns=["lon", "lat", "year", "month", "day", "measure", "model", "observation"],
    )
    measures.to_csv(path, index=False)
    some = matchup_map.selected(path, months=[3], lon_lim=[-5, 0], lat_lim=[49, 51])
    pd.testing.assert_frame_equal(some, measures.iloc[:2], check_dtype=False)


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


def test_a_series_pops_out_and_a_single_value_does_nothing(opened):
    page = opened
    ready(page, "m01")
    # by variable: nitrate at the surface comes first
    assert state(page)["kinds"] == [SERIES, VALUE]
    assert page.evaluate("OceanValMap.about(1, 'click')") == "no plot (one value)"
    click(page, 1)
    page.wait_for_timeout(400)
    assert page.is_hidden("#ov-map-dialog") and state(page)["drawn"] is None
    # nothing is written below the map
    assert page.locator("main").inner_text().strip().endswith("2001")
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


def tick(page, *names):
    """Tick these months only, in the list."""
    if page.is_hidden("#ov-map-month-list"):
        page.click("#ov-map-months")
    everything = page.get_by_label("All months")
    everything.check()
    everything.uncheck()
    for name in names:
        page.get_by_label(name, exact=True).check()


def labels(page):
    return page.locator("#ov-map-month-list label").all_inner_texts()


def test_the_months_are_ticked_for_each_matchup(opened):
    page = opened
    ready(page, "m01")
    assert page.inner_text("#ov-map-months") == "All months" and page.is_hidden("#ov-map-month-list")
    page.click("#ov-map-months")
    assert labels(page) == ["All months", "February", "August"]
    tick(page, "August")
    # it stays open, to tick more
    assert page.is_visible("#ov-map-month-list") and page.inner_text("#ov-map-months") == "August"
    # August alone: the place of two months now has one value
    assert state(page)["kinds"] == [VALUE, VALUE]
    assert page.inner_text("#ov-map-about") == "2 locations, 2 matchups at the surface, 2001"
    page.keyboard.press("Escape")
    assert page.is_hidden("#ov-map-month-list")
    click(page, 0)
    page.wait_for_timeout(400)
    assert page.is_hidden("#ov-map-dialog")
    # another matchup starts at all of its own months
    page.get_by_role("button", name="Temperature (ICES, all depths)").click()
    ready(page, "m02")
    assert page.inner_text("#ov-map-months") == "All months"
    tick(page, "March")
    assert labels(page) == ["All months", "March", "July"]
    assert state(page)["locations"] == 3
    # a click elsewhere closes the list
    page.click("h1")
    assert page.is_hidden("#ov-map-month-list")
    click(page, 0)
    pop_out(page)
    # only March's times, of both years
    assert page.locator("#ov-map-times option").all_inner_texts() == ["4 March 2001", "9 March 2002"]
    page.keyboard.press("Escape")
    # and the first keeps the months it had
    page.get_by_role("button", name="Nitrate (GLODAPv3)").click()
    ready(page, "m01")
    assert page.inner_text("#ov-map-months") == "August" and state(page)["months"] == [8]
    page.click("#ov-map-months")
    assert page.get_by_label("August").is_checked() and not page.get_by_label("February").is_checked()


def test_no_month_ticked_is_an_empty_map(opened):
    page = opened
    ready(page, "m01")
    tick(page)
    assert page.inner_text("#ov-map-months") == "No months"
    assert state(page)["locations"] == 0 and state(page)["months"] == []
    assert page.inner_text("#ov-map-about") == "Tick a month to see its matchups"
    page.get_by_label("All months").check()
    assert state(page)["locations"] == 2 and state(page)["months"] == [2, 8]


def several_months():
    """A station with profiles in three months (the depths of which partly differ), one sampled once in each of two, and
    one only in the month left out."""
    rows = []
    for year, month, depths, warm in ((2001, 3, (1.0, 10.0), 0.0), (2002, 5, (10.0, 50.0, 90.0), 1.0), (2003, 7, (5.0,), 4.0)):
        rows += [(-4.0, 50.0, year, month, 1, depth, 10 + warm - depth / 100, 9.0) for depth in depths]
    rows += [(-2.0, 49.0, 2001, 3, 2, 3.0, 8.0, 8.5), (-2.0, 49.0, 2004, 5, 2, 3.0, 14.0, 12.0)]
    rows.append((-1.0, 51.0, 2001, 7, 3, 2.0, 7.0, 6.0))
    return pd.DataFrame(rows, columns=["lon", "lat", "year", "month", "day", "depth", "model", "observation"])


def test_several_months_are_put_together(browser, build, book, tmp_path):
    matchup_map.save_config(str(book), [saved(tmp_path / "several", several_months())])
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    page.set_default_timeout(10000)
    page.goto(f"file://{build()}/matchup_map.html")
    ready(page, "m01")
    tick(page, "March", "May")
    assert page.inner_text("#ov-map-months") == "Mar, May" and state(page)["months"] == [3, 5]
    df = several_months().query("month in [3, 5]")
    at = df.groupby("lon")
    assert state(page)["locations"] == at.ngroups == 2
    assert state(page)["kinds"] == [PROFILE, SERIES]
    assert page.inner_text("#ov-map-about") == f"2 locations, {len(df)} matchups, 2001 to 2004"
    bias = (df.model - df.observation).groupby(df.lon).mean()
    for i, lon in enumerate(bias.index):
        mine = at.get_group(lon)
        assert page.evaluate("i => OceanValMap.about(i, 'bias')", i) == page.evaluate(
            "x => OceanValMap.number(x)", float(bias[lon])) + " °C"
        depths, times = mine.depth.nunique(), len(mine[["year", "month", "day"]].drop_duplicates())
        assert page.evaluate("i => OceanValMap.about(i, 'counts')", i) == (
            f"{depths} depth{'' if depths == 1 else 's'}, {times} time{'' if times == 1 else 's'}")
    page.click("h1")
    click(page, 0)
    pop_out(page)
    assert page.locator("#ov-map-times option").all_inner_texts() == ["1 March 2001", "1 May 2002"]
    page.close()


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


# ---- the area shown, and the tools ----


def map_ranges(page):
    """The longitudes and latitudes the map shows: [west, east, south, north]."""
    return page.evaluate("""() => {
        const figure = [...Bokeh.index].find((view) => view.frame && view.model.x_range.name === "mm-x").model;
        return [figure.x_range.start, figure.x_range.end, figure.y_range.start, figure.y_range.end]; }""")


def show_area(page, west, east, south, north):
    page.evaluate("""([west, east, south, north]) => {
        const figure = [...Bokeh.index].find((view) => view.frame && view.model.x_range.name === "mm-x").model;
        figure.x_range.setv({start: west, end: east});
        figure.y_range.setv({start: south, end: north});
    }""", [west, east, south, north])


def line_of(df, area):
    """What the line above the map says of the rows of df (a matchup through the water column) in an area."""
    west, east, south, north = area
    inside = df[df.lon.between(west, east) & df.lat.between(south, north)]
    if inside.empty:
        return "No matchups in the area shown"
    places, rows = len(inside[["lon", "lat"]].drop_duplicates()), len(inside)
    first, last = inside.year.min(), inside.year.max()
    return (f"{places} location{'' if places == 1 else 's'}, {rows} matchup{'' if rows == 1 else 's'}, {first}"
            + ("" if first == last else f" to {last}"))


def says_what_is_shown(page, df):
    """Waits for the line above the map to be that of the area shown now, and returns it."""
    text = line_of(df, map_ranges(page))
    page.wait_for_function("text => document.getElementById('ov-map-about').textContent === text", arg=text)
    return text


def profiles_page(page):
    ready(page, "m01")
    page.get_by_role("button", name="Temperature (ICES, all depths)").click()
    ready(page, "m02")
    page.wait_for_function(RIGHT)
    assert says_what_is_shown(page, profiles()) == "4 locations, 14 matchups, 2001 to 2002"


def test_the_line_counts_only_what_is_in_the_area_shown(opened):
    page = opened
    profiles_page(page)
    show_area(page, -3.5, -1.5, 49.3, 50.2)
    assert says_what_is_shown(page, profiles()) == "2 locations, 4 matchups, 2001"
    # between the locations (an area beyond the map's limits, which its tools cannot reach, Bokeh makes one of no width)
    show_area(page, -3.8, -3.4, 49.6, 49.8)
    assert says_what_is_shown(page, profiles()) == "No matchups in the area shown"
    show_area(page, -5.0, 0.0, 49.0, 51.0)
    assert says_what_is_shown(page, profiles()) == "4 locations, 14 matchups, 2001 to 2002"
    # with months ticked too
    show_area(page, -3.5, -0.5, 49.3, 50.8)
    tick(page, "March")
    says_what_is_shown(page, profiles().query("month == 3"))
    assert page.inner_text("#ov-map-about") == "2 locations, 2 matchups, 2001 to 2002"
    tick(page, "March", "July")
    says_what_is_shown(page, profiles())


def test_the_line_follows_the_maps_own_tools(opened):
    page = opened
    profiles_page(page)
    # a box drawn round the two locations in the middle
    page.locator('.ov-map-figure [title="Box Zoom"]').click()
    one, two = (page.evaluate("i => OceanValMap.where(i)", i) for i in (1, 2))
    page.mouse.move(min(one[0], two[0]) - 12, min(one[1], two[1]) - 12)
    page.mouse.down()
    page.mouse.move(max(one[0], two[0]) + 12, max(one[1], two[1]) + 12, steps=8)
    page.mouse.up()
    page.wait_for_function("() => !document.getElementById('ov-map-about').textContent.startsWith('4 locations')")
    assert says_what_is_shown(page, profiles()).startswith("2 locations, 4 matchups")
    page.locator('.ov-map-figure [title="Reset"]').click()
    page.wait_for_function("() => document.getElementById('ov-map-about').textContent.startsWith('4 locations')")
    says_what_is_shown(page, profiles())


def test_the_tools_are_under_the_map_at_its_left(opened):
    page = opened
    ready(page, "m01")
    page.wait_for_function(RIGHT)
    page.wait_for_timeout(300)
    found = page.evaluate("""() => {
        const buttons = [];
        const walk = (root) => root.querySelectorAll("*").forEach((node) => {
            if (node.classList.contains("bk-tool-icon")) {
                const box = node.getRootNode().host.getBoundingClientRect();
                buttons.push({left: box.left, top: box.top, width: box.width, height: box.height, bottom: box.bottom});
            }
            if (node.shadowRoot) walk(node.shadowRoot);
        });
        walk(document.getElementById("ov-map-figure"));
        const view = [...Bokeh.index].find((view) => view.frame && view.model.x_range.name === "mm-x");
        const box = view.el.getBoundingClientRect();
        return {buttons, left: box.left + view.frame.bbox.left, under: box.top + view.frame.bbox.bottom,
                bottom: document.getElementById("ov-map-figure").getBoundingClientRect().bottom};
    }""")
    buttons = found["buttons"]
    assert len(buttons) == 6
    assert {(round(x["width"]), round(x["height"])) for x in buttons} == {(48, 48)}
    # from the left of the map, clear of the longitudes under it, and inside the figure
    assert min(x["left"] for x in buttons) == pytest.approx(found["left"], abs=2)
    assert min(x["top"] for x in buttons) >= found["under"] + 30
    assert max(x["bottom"] for x in buttons) <= found["bottom"] + 1
