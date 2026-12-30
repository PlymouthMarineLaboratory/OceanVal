"""View simulation output's existing validation (oceanval.matchup_viewer), over HTTP: the steps to it, and what is shown of
a gridded and of a point matchup, against the values the files were made of (tests/matchup_files.py) and against xarray's
reading of them. tests/test_matchup_viewer_browser.py has its pages in a browser."""

import base64
import gzip
import json
import os
import time
import urllib.error
import urllib.request

import matchup_files as made
import numpy as np
import pandas as pd
import pytest
import xarray as xr
from test_app import get, get_json, leftover_dir, post  # noqa: F401 (leftover_dir is autouse)
from test_matchup_map import profiles, surface

from oceanval import matchup_viewer
from oceanval.app import App
from oceanval.matchup_viewer import SURFACE, time_words


@pytest.fixture(scope="module")
def validation(tmp_path_factory):
    """A validation of a climatology with depths, a series of three years, a single mean over depth and point matchups."""
    folder = str(tmp_path_factory.mktemp("validation"))
    made.gridded(folder, depths=made.DEPTHS)
    made.gridded(folder, "temperature", "OSTIA", years=(2001, 2002, 2003), climatology=False, unit="degC")
    made.gridded(folder, "temperature", "WOA23", unit="degC")
    made.gridded(folder, "phosphate", "NSBC", months=(1,), depth_mean=[0, 200], model_years=(2001, 2001))
    made.gridded(folder, "chlorophyll", "OCCCI", scale=0.02, unit="mg/m^3")
    made.point(folder, profiles())
    made.point(folder, surface(), layer="surface")
    return folder


def _start(folder):
    app = App(cwd=str(folder))
    app.leftovers_asked = True
    app.start()
    return app


@pytest.fixture
def app(validation):
    app = _start(validation)
    yield app
    app.close()


def _open(app, kind="gridded", data_dir=""):
    if app.view == "home":
        assert post(app, "/api/choose", {"action": "viewer_menu"})[0] == 200
    if app.view == "viewer_menu":
        assert post(app, "/api/choose", {"action": "matchups_menu"})[0] == 200
    return post(app, "/api/matchup/view", {"kind": kind, "data_dir": data_dir})


def _ask(app, what, key="nitrate/WOA23", **query):
    return get_json(app, f"/api/matchup/{what}", key=key, **query)[1]


def _values(app, reply, x, y, key="nitrate/WOA23"):
    """What the maps of a reply have at a place."""
    drawn = {name: found["drawn"] for name, found in reply["maps"].items()}
    if reply.get("difference", {}).get("ok"):
        drawn["difference"] = reply["difference"]["drawn"]
    return _ask(app, "values", key, x=x, y=y, drawn=json.dumps(drawn))["values"]


def _click(app, x=25, y=25, key="nitrate/WOA23", step=0, level=SURFACE, **query):
    drawn = _ask(app, "maps", key, step=step, level=level)["maps"]["model"]["drawn"]
    return _ask(app, "point", key, x=x, y=y, step=step, level=level, drawn=drawn, **query)


def _plot(app, kind, found, key="nitrate/WOA23", step=0, level=SURFACE, **query):
    """A plot of a cell clicked, asked for until all of it is read: ({name: its data}, the reply)."""
    seen = ""
    for _ in range(200):
        reply = _ask(app, "point/plot", key, kind=kind, cell=json.dumps(found["cell"]), step=step, level=level, page="p", seen=seen, **query)
        assert reply["ok"], reply
        if reply["complete"]:
            return _sources(reply["item"]), reply
        seen = reply["seen"]
    raise AssertionError("the plot was never complete")


def _array(value):
    if isinstance(value, dict) and value.get("type") == "ndarray":
        raw = base64.b64decode(value["array"]["data"])
        # (Bokeh compresses the larger ones)
        raw = gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw
        return np.frombuffer(raw, dtype=value["dtype"]).reshape(value["shape"])
    if isinstance(value, dict) and value.get("type") == "number":
        return float(value["value"])
    if not isinstance(value, list):
        return value
    every = [_array(one) if isinstance(one, dict) else one for one in value]
    # (the pieces of a shaded range with gaps in it are of different lengths)
    return every if len({np.shape(one) for one in every}) > 1 else np.array(every)


def _sources(item):
    """The named data of a figure's json_item: {name: {column: values}}."""
    found = {}

    def look(node):
        if isinstance(node, dict):
            attributes = node.get("attributes") or {}
            if node.get("name") == "ColumnDataSource" and attributes.get("name"):
                entries = attributes["data"].get("entries", []) if isinstance(attributes["data"], dict) else attributes["data"]
                found[attributes["name"]] = {key: _array(values) for key, values in entries}
            for value in node.values():
                look(value)
        elif isinstance(node, list):
            for value in node:
                look(value)

    look(item["doc"])
    return found


# ---- the steps to it ----

def test_the_steps_there_and_back(app, validation):
    page = get(app, "/")[1]
    assert "Interactively view netCDF files or an existing validation" in page
    # nothing is opened but from the step before it
    for action in ("viewer", "matchups_menu"):
        assert post(app, "/api/choose", {"action": action})[0] == 409
    assert post(app, "/api/matchup/view", {"kind": "gridded", "data_dir": ""})[0] == 409
    assert _open(app)[0] == 200
    shown = get_json(app, "/api/state")[1]
    assert shown["view"] == "matchup_maps" and shown["matchup_viewer"]["data_dir"] == validation
    assert [one["key"] for one in shown["matchup_viewer"]["gridded"]] == [
        "chlorophyll/OCCCI", "nitrate/WOA23", "phosphate/NSBC", "temperature/OSTIA", "temperature/WOA23",
    ]
    assert [one["key"] for one in shown["matchup_viewer"]["point"]] == ["temperature/ICES/all", "temperature/ICES/surface"]
    assert _ask(app, "open")["ok"] and len(app._matchups_open) == 1
    for view in ("matchups_menu", "viewer_menu", "home"):
        assert post(app, "/api/back")[0] == 200
        assert app.view == view and not app._matchups_open
    # the directory is remembered, and what is asked for after it was left is not given
    assert get_json(app, "/api/state")[1]["matchup_viewer"]["data_dir"] == validation
    assert not _ask(app, "open")["ok"]


def test_a_directory_with_one_kind_or_none(app, tmp_path):
    made.gridded(str(tmp_path / "one"))
    os.makedirs(tmp_path / "none")
    assert _open(app, "point", str(tmp_path / "one"))[0] == 409
    assert _open(app, "gridded", str(tmp_path / "none"))[0] == 409
    assert _open(app, "gridded", str(tmp_path / "missing"))[0] == 409
    assert _open(app, "other", str(tmp_path / "one"))[0] == 409
    assert app.view == "matchups_menu"
    assert _open(app, "gridded", str(tmp_path / "one"))[0] == 200
    assert _ask(app, "open")["ok"]
    # those of the directory before are not there
    assert not _ask(app, "open", "temperature/OSTIA")["ok"]


def test_restart_lets_go_of_the_matchups(app):
    _open(app)
    assert _ask(app, "open")["ok"]
    assert post(app, "/api/restart_all")[0] == 200
    assert app.view == "home" and not app._matchups_open and app.matchups_dir is None


def test_a_matchup_made_again_is_read_again(tmp_path):
    path = made.gridded(str(tmp_path))
    app = _start(tmp_path)
    try:
        _open(app)
        before = _values(app, _ask(app, "maps", step=0), 25, 25)["model"]
        made.gridded(str(tmp_path), scale=2.0)
        os.utime(path, (1, 1))
        assert _values(app, _ask(app, "maps", step=0), 25, 25)["model"] == pytest.approx(2 * before, rel=1e-5)
    finally:
        app.close()


def test_a_file_without_the_observations_is_said_in_words(tmp_path):
    path = made.gridded(str(tmp_path))
    with xr.open_dataset(path, decode_times=False) as ds:
        kept = ds.drop_vars("observation").load()
    kept.to_netcdf(path)
    app = _start(tmp_path)
    try:
        _open(app)
        reply = _ask(app, "open")
        assert not reply["ok"] and "does not have the model and the observations" in reply["error"]
    finally:
        app.close()


# ---- what a matchup is of ----

def test_a_climatology_is_of_months_and_depths(app):
    _open(app)
    found = _ask(app, "open")
    assert found["times"][:2] == ["January", "February"] and len(found["times"]) == 12
    assert found["about"] == "Climatology. Model years: 2000 to 2004."
    assert [level["text"] for level in found["levels"]] == ["Surface", "5 m", "50 m", "200 m", "1000 m"]
    assert [level["level"] for level in found["levels"]] == [-1, 0, 1, 2, 3]
    assert found["units"] == "mmol m⁻³" and found["log"] is False


def test_the_other_matchups_times_and_depths(app):
    _open(app)
    series = _ask(app, "open", "temperature/OSTIA")
    assert series["times"][0] == "January 2001" and series["times"][-1] == "December 2003" and series["about"] == ""
    assert series["units"] == "°C" and [level["text"] for level in series["levels"]] == ["Surface"]
    mean = _ask(app, "open", "phosphate/NSBC")
    assert mean["times"] == ["Mean over time"] and mean["levels"] == [{"level": -1, "text": "Mean of 0 to 200 m"}]
    assert mean["about"] == "Climatology. Model years: 2001."
    assert _ask(app, "open", "chlorophyll/OCCCI")["log"] is True


@pytest.mark.parametrize("times, resolution, climatology, words", [
    (["1993-01-16", "1993-02-15"], "monthly", True, ["January", "February"]),
    (["1993-01-16", "1994-01-15"], "monthly", True, ["January 1993", "January 1994"]),
    (["1993-07-01"], "", True, ["Mean over time"]),
    (["1993-07-01"], "", False, ["July 1993"]),
    (["2001-03-04 12:00", "2001-03-05 12:00"], "daily", False, ["4 March 2001", "5 March 2001"]),
    (["2001-07-01", "2002-07-01"], "annual", False, ["2001", "2002"]),
    (["2001-07-01 00:00", "2001-07-01 06:00"], "6-hourly", False, ["2001-07-01 00:00", "2001-07-01 06:00"]),
    (["Step 1", "Step 2"], "", False, ["Step 1", "Step 2"]),
])
def test_times_in_words(times, resolution, climatology, words):
    assert time_words(times, resolution, climatology) == words


# ---- the maps ----

@pytest.mark.parametrize("step, level, depth", [(0, SURFACE, 0.0), (6, SURFACE, 0.0), (6, 0, 5.0), (3, 2, 200.0)])
def test_the_maps_have_the_files_values(app, step, level, depth):
    _open(app)
    reply = _ask(app, "maps", step=step, level=level, difference=1)
    assert reply["ok"] and reply["difference"]["ok"] and reply["units"] == "mmol m⁻³"
    # their own units are different texts, but the values are in one: nothing is converted
    assert reply["notes"] == [] and not reply["difference"]["note"]
    assert reply["maps"]["model"]["clim"] == reply["maps"]["observation"]["clim"] == reply["clim"]
    for x, y in ((25, 25), (-105, -25), (155, 65)):
        got = _values(app, reply, x, y)
        model, seen = made.model_at(x, y, step + 1, depth), float(made.observed_at(x, y, step + 1, depth))
        assert got["model"] == pytest.approx(model, rel=1e-5) and got["observation"] == pytest.approx(seen, rel=1e-5)
        assert got["difference"] == pytest.approx(model - seen, abs=1e-4)
    # land, and what is under the sea bed
    assert set(_values(app, reply, -105, -65).values()) == {None}


@pytest.mark.parametrize("lon, lat", [
    (np.array([0.0, 1, 3, 6, 10, 15]), np.array([40.0, 41, 43, 46, 50])),
    tuple(np.array(grid) for grid in np.broadcast_arrays(
        np.linspace(-10, 10, 6)[None, :] + np.linspace(0, 3, 5)[:, None], np.linspace(45, 55, 5)[:, None] + np.linspace(0, 2, 6)[None, :],
    )),
    (np.arange(5.0, 360, 10), made.LAT),
], ids=["uneven", "curvilinear", "0 to 360"])
def test_other_grids(tmp_path, lon, lat):
    path = made.gridded(str(tmp_path), lon=lon, lat=lat)
    app = _start(tmp_path)
    try:
        _open(app)
        reply = _ask(app, "maps", step=4, difference=1)
        assert reply["ok"] and reply["difference"]["ok"], reply
        lons, lats = made.grid(lon, lat)
        with xr.open_dataset(path, decode_times=False) as ds:
            model, seen = ds.model.values[4], ds.observation.values[4, 0]
        for at in ((1, 1), (3, 4), (2, 3)):
            x, y = float(lons[at]), float(lats[at])
            # the maps are of -180 to 180, whatever the file has
            got = _values(app, reply, x, y)
            assert got["model"] == pytest.approx(model[at], rel=1e-5), at
            assert got["difference"] == pytest.approx(model[at] - seen[at], abs=1e-4)
            clicked = _click(app, x, y, step=4)
            assert clicked["found"] and [q["kind"] for q in clicked["plots"]] == ["seasonal"]
            drawn, _ = _plot(app, "seasonal", clicked)
            assert drawn["pt-line"]["model"][4] == pytest.approx(model[at], rel=1e-5)
    finally:
        app.close()


def test_one_scale_for_every_time_and_both_maps(app):
    _open(app)
    with xr.open_dataset(os.path.join(app.cwd, "oceanval_matchups/gridded/nitrate/WOA23_nitrate_surface.nc"), decode_times=False) as ds:
        both = np.concatenate([ds.model.values.ravel(), ds.observation.values.ravel()])
        apart = float(np.nanmax(np.abs(ds.model.values - ds.observation.values[:, 0])))
    got = _ask(app, "limits", level=SURFACE)
    assert (got["vmin"], got["vmax"], got["dmax"]) == pytest.approx((np.nanmin(both), np.nanmax(both), apart))
    # a logarithmic scale is the same on both maps, though neither has the least value at this time
    key = "chlorophyll/OCCCI"
    got = _ask(app, "limits", key, level=SURFACE, log=1)
    reply = _ask(app, "maps", key, step=0, log=1, vmin=got["vmin"], vmax=got["vmax"])
    assert reply["maps"]["model"]["clim"] == reply["maps"]["observation"]["clim"] == pytest.approx([got["vmin"], got["vmax"]])
    # and each time's own is narrower
    assert _ask(app, "maps", key, step=0, log=1)["clim"][0] > got["vmin"]


# ---- a click ----

def test_a_click_offers_what_there_is(app):
    _open(app)
    kinds = lambda found: [plot["kind"] for plot in found["plots"]]
    found = _click(app)
    assert found["found"] and kinds(found) == ["seasonal", "profile", "meanprofile"]
    assert found["title"] == "Nitrate concentration" and found["units"] == "mmol m⁻³" and found["place"] == "25°E, 25°N"
    # the westernmost column is not in the depths' file
    assert kinds(_click(app, x=-175)) == ["seasonal"]
    assert kinds(_click(app, key="temperature/OSTIA")) == ["series", "seasonal"]
    # one value of each is said, as there is nothing to plot
    lone = _click(app, key="phosphate/NSBC")
    model, seen = made.model_at(25, 25, 1), float(made.observed_at(25, 25, 1))
    assert lone["plots"] == [] and lone["value"] == f"Model {model:.4g} mmol m⁻³, Observations {seen:.4g} mmol m⁻³"
    land = _click(app, x=-105, y=-65)
    assert land == {"ok": True, "found": False, "text": "There is no data there."}


def test_a_series_has_both_lines(app):
    key = "temperature/OSTIA"
    _open(app)
    drawn, reply = _plot(app, "series", _click(app, key=key), key)
    years = [2001 + month // 12 for month in range(36)]
    model = [made.model_at(25, 25, month % 12 + 1, year=years[month] - 2001) for month in range(36)]
    np.testing.assert_allclose(drawn["pt-line"]["vmodel"], model, rtol=1e-5)
    np.testing.assert_allclose(drawn["pt-line"]["vobservation"], np.array(model) - 1, rtol=1e-5)
    # the years' mean of each month, and their range
    drawn, _ = _plot(app, "seasonal", _click(app, key=key), key)
    np.testing.assert_allclose(drawn["pt-line"]["model"], [made.model_at(25, 25, month, year=1) for month in range(1, 13)], rtol=1e-5)
    band = np.array(drawn["pt-band-observation"]["across"][0])
    first = float(made.observed_at(25, 25, 1))
    assert band[0] == pytest.approx(first, rel=1e-5) and band[-1] == pytest.approx(first + 1, rel=1e-5)


def test_a_climatologys_seasonal_cycle_has_no_range(app):
    _open(app)
    drawn, reply = _plot(app, "seasonal", _click(app))
    assert not [name for name in drawn if name.startswith("pt-band")]
    np.testing.assert_allclose(drawn["pt-line"]["observation"], [float(made.observed_at(25, 25, month)) for month in range(1, 13)], rtol=1e-5)
    # the depths there are data at, with the surface's
    assert [level["level"] for level in reply["depths"]] == [-1, 0, 1, 2]
    # at another depth
    drawn, _ = _plot(app, "seasonal", _click(app), level=2)
    np.testing.assert_allclose(drawn["pt-line"]["model"], [made.model_at(25, 25, month, 200) for month in range(1, 13)], rtol=1e-5)


@pytest.mark.parametrize("level", [SURFACE, 1])
def test_the_profiles_are_of_the_cell_clicked(app, level):
    _open(app)
    found = _click(app, x=-25, step=6, level=level)
    drawn, _ = _plot(app, "profile", found, step=6, level=level)
    np.testing.assert_allclose(drawn["pt-line"]["y"], made.DEPTHS)
    np.testing.assert_allclose(drawn["pt-line"]["model"], made.model_at(-25, 25, 7, made.DEPTHS), rtol=1e-5)
    np.testing.assert_allclose(drawn["pt-line"]["observation"], made.observed_at(-25, 25, 7, made.DEPTHS), rtol=1e-5)
    # the mean of the twelve months, in which the cosine of the cycle is nothing
    drawn, _ = _plot(app, "meanprofile", found, step=6, level=level)
    np.testing.assert_allclose(drawn["pt-line"]["model"], made.model_at(-25, 25, 4, made.DEPTHS), rtol=1e-5)
    assert "pt-band-model" in drawn
    # east of Greenwich the sea bed is above the deepest
    drawn, _ = _plot(app, "profile", _click(app, x=25), step=0)
    assert drawn["pt-line"]["model"][:3] == pytest.approx(made.model_at(25, 25, 1, made.DEPTHS[:3]), rel=1e-5)
    assert len(drawn["pt-dots-model"]["y"]) == 3


def test_the_lines_are_the_reports_colours(app):
    from oceanval.plotnine_figures import LINES

    _open(app)
    _, reply = _plot(app, "seasonal", _click(app))
    text = json.dumps(reply["item"])
    assert LINES["Model"] in text and LINES["Observations"] in text
    assert '"Observations"' in text and '"Model"' in text


@pytest.mark.parametrize("key, kind, level", [
    ("temperature/OSTIA", "series", SURFACE), ("nitrate/WOA23", "seasonal", SURFACE), ("nitrate/WOA23", "seasonal", 2),
    ("chlorophyll/OCCCI", "seasonal", SURFACE),
])
def test_a_click_on_the_difference_is_the_bias_over_time(app, key, kind, level):
    _open(app)
    found = _click(app, key=key, level=level, of="difference")
    assert [(plot["kind"], plot["title"]) for plot in found["plots"]] == [(kind, "Time series of the bias")]
    assert found["title"].endswith(" bias")
    # (as the maps of chlorophyll are, which the bias, here below and above 0, never is)
    for x, y in ((25, 25), (25, -25)):
        found = _click(app, x, y, key=key, level=level, of="difference")
        drawn, reply = _plot(app, kind, found, key, level=level, of="difference", log=1)
        variable, source = key.split("/")
        name = f"{source}_{variable}_{'surface' if level == SURFACE else 'vertical'}.nc"
        with xr.open_dataset(os.path.join(app.cwd, "oceanval_matchups/gridded", variable, name), decode_times=False) as ds:
            at = ds.sel(lon=x, lat=y).isel(depth=max(level, 0))
            np.testing.assert_allclose(drawn["pt-line"]["vbias"], at.model.values - at.observation.values, atol=1e-5)
        assert reply["notes"] == [] and "LogScale" not in json.dumps(reply["item"])
        assert " bias (" in json.dumps(reply["item"], ensure_ascii=False)
        assert ("depths" in reply) == (key == "nitrate/WOA23")


def test_a_bias_with_nothing_to_plot(app):
    _open(app)
    lone = _click(app, key="phosphate/NSBC", of="difference")
    assert lone["plots"] == [] and lone["value"] == "Bias +1 mmol m⁻³"
    assert _click(app, x=-105, y=-65, of="difference")["text"] == "There is no data there."
    found = _click(app, of="difference")
    assert not _ask(app, "point/plot", kind="profile", cell=json.dumps(found["cell"]), step=0, level=SURFACE, page="p", of="difference")["ok"]


# ---- the point matchups ----

def test_a_point_matchups_data_are_written_and_removed(app):
    _open(app, "point")
    reply = _ask(app, "points", "temperature/ICES/all")
    assert reply["ok"] and reply["source"] == "ICES"
    folder = app._points_folder.name
    status, text = get(app, "/api/matchup/points/file", name=f"{reply['id']}.js")[:2]
    assert status == 200 and text.startswith(f'OceanValMap.index("{reply["id"]}"')
    # it is written once, and another is given other names
    assert _ask(app, "points", "temperature/ICES/all") == reply
    assert _ask(app, "points", "temperature/ICES/surface")["id"] != reply["id"]
    # only the files made for it are given
    open(os.path.join(folder, "other.js"), "w").close()
    for name in ("other.js", "../app.py", "", "m99.js", f"{reply['id']}.js/../other.js"):
        assert get(app, "/api/matchup/points/file", name=name)[0] == 404
    assert not _ask(app, "points", "salinity/ICES/all")["ok"]
    assert post(app, "/api/back")[0] == 200
    deadline = time.monotonic() + 10
    while os.path.exists(folder) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not os.path.exists(folder)
    assert get(app, "/api/matchup/points/file", name=f"{reply['id']}.js")[0] == 404
    # a page keeps the data it has loaded by their names, so they are never used again
    _open(app, "point")
    assert _ask(app, "points", "temperature/ICES/all")["id"] not in (reply["id"], "m02")


def test_a_point_matchup_between_two_depths(app, tmp_path):
    _open(app, "point")
    whole = _ask(app, "points", "temperature/ICES/all")
    assert whole["depths"] == [None, None] and _ask(app, "points", "temperature/ICES/surface")["depths"] is None
    some = _ask(app, "points", "temperature/ICES/all", depths="[10, 20]")
    assert some["depths"] == [10, 20] and some["id"] != whole["id"]
    assert " from 10 to 20 m" in get(app, "/api/matchup/points/file", name=f"{some['id']}.js")[1]
    none = _ask(app, "points", "temperature/ICES/all", depths="[60, 70]")
    there = sorted(profiles().year.unique().tolist())
    assert none == {"ok": False, "error": "There are no matchups between 60 and 70 m.", "depths": [60, 70],
                    "years": [there[0], there[-1]], "all_years": there}
    assert not _ask(app, "points", "temperature/ICES/all", depths="[9, 1]")["ok"]
    reply = _save(app, depths=[10, 20], directory=str(tmp_path), name="deep")
    expected = profiles().query("10 <= depth <= 20")
    assert reply["rows"] == len(expected) == 4
    pd.testing.assert_frame_equal(pd.read_csv(tmp_path / "deep.csv"), expected.reset_index(drop=True), check_dtype=False)
    # only the last few maps are kept, and that looked at again is one of them
    made = []
    for depth in range(matchup_viewer.POINT_MAPS):
        made.append(_ask(app, "points", "temperature/ICES/all", depths=f"[0, {depth + 1}]")["id"])
        assert _ask(app, "points", "temperature/ICES/all", depths="[10, 20]")["id"] == some["id"]
    names = os.listdir(app._points_folder.name)
    assert {name[:-3].split("_")[0] for name in names} == {some["id"], *made[1:]}
    assert _ask(app, "points", "temperature/ICES/all")["id"] not in (whole["id"], *made)


@pytest.mark.parametrize("path", [
    *(f"/api/matchup/{name}" for name in ("open", "maps", "limits", "values", "point", "point/plot", "points", "points/file")),
    "/matchup_map.js", "/bokeh-gl.min.js",
])
def test_nothing_is_given_without_the_windows_token(app, path):
    with pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.urlopen(f"http://127.0.0.1:{app.port}{path}?token=wrong")
    assert error.value.code == 403


def test_the_scripts_are_given(app):
    assert "window.OceanValMap" in get(app, "/matchup_map.js")[1]
    assert get(app, "/bokeh-gl.min.js")[0] == 200


def test_every_kind_has_a_view():
    from oceanval.app import MATCHUP_REPLIES

    assert set(matchup_viewer.VIEWS) == {"gridded", "point"}
    assert all(callable(getattr(App, name)) for name in MATCHUP_REPLIES.values())


def test_a_point_matchup_of_some_years(tmp_path):
    rows = pd.concat([profiles().assign(year=2001), profiles().iloc[::2].assign(year=2003)], ignore_index=True)
    made.point(str(tmp_path), rows)
    app = _start(tmp_path)
    try:
        _open(app, "point")
        whole = _ask(app, "points", "temperature/ICES/all")
        assert whole["years"] == [2001, 2003] and whole["all_years"] == [2001, 2003]
        later = _ask(app, "points", "temperature/ICES/all", years="[2003, 2003]")
        assert later["years"] == [2003, 2003] and later["id"] != whole["id"]
        assert not _ask(app, "points", "temperature/ICES/all", years="[2003, 2001]")["ok"]
        reply = _save(app, years=[2003, 2003], directory=str(tmp_path), name="later")
        assert reply["rows"] == len(profiles().iloc[::2])
        assert set(pd.read_csv(tmp_path / "later.csv").year) == {2003}
    finally:
        app.close()


def test_a_point_matchup_with_no_year_has_no_choice_of_them(tmp_path):
    made.point(str(tmp_path), profiles().drop(columns="year", errors="ignore"))
    app = _start(tmp_path)
    try:
        _open(app, "point")
        reply = _ask(app, "points", "temperature/ICES/all", years="[2001, 2001]")
        assert reply["ok"] and reply["years"] is None and reply["all_years"] == []
    finally:
        app.close()


# ---- saving the point matchups selected on the map ----


def _save(app, **form):
    asked = {"key": "temperature/ICES/all", "months": None, "lon": [-180, 180], "lat": [-90, 90], "replace": False, **form}
    status, reply = post(app, "/api/matchup/points/save", asked)
    assert status == 200
    return reply


def test_the_matchups_selected_are_saved_as_a_csv(app, tmp_path):
    assert _open(app, "point")[0] == 200
    reply = _save(app, months=[3], lon=[-3.5, 0.0], lat=[49.0, 51.0], directory=str(tmp_path), name="some")
    assert reply == {"ok": True, "path": str(tmp_path / "some.csv"), "rows": 2}
    expected = profiles().query("month == 3 and -3.5 <= lon <= 0 and 49 <= lat <= 51")
    pd.testing.assert_frame_equal(pd.read_csv(tmp_path / "some.csv"), expected.reset_index(drop=True), check_dtype=False)
    # a file that is there is only written over when told to
    before = (tmp_path / "some.csv").read_text()
    assert _save(app, directory=str(tmp_path), name="some.csv") == {"ok": False, "exists": "some.csv"}
    assert (tmp_path / "some.csv").read_text() == before
    assert _save(app, directory=str(tmp_path), name="some", replace=True)["rows"] == len(profiles()) == 14
    pd.testing.assert_frame_equal(pd.read_csv(tmp_path / "some.csv"), profiles(), check_dtype=False)
    # an extension typed is not doubled, whatever its case
    assert _save(app, directory=str(tmp_path), name=" Other.CSV ")["path"] == str(tmp_path / "Other.CSV")
    # with no directory, it is the one oceanval was run from, and the path is shown from there
    reply = _save(app, key="temperature/ICES/surface", directory="", name="here")
    assert reply == {"ok": True, "path": "here.csv", "rows": 3}
    os.remove(os.path.join(app.cwd, "here.csv"))


def test_what_cannot_be_saved_is_said_in_words(app, tmp_path):
    assert _open(app, "point")[0] == 200
    for name in ("", "  ", "a/b", "../up"):
        assert _save(app, directory=str(tmp_path), name=name)["error"] == "Give a file name, with no directories in it."
    assert _save(app, directory=str(tmp_path / "gone"), name="x")["error"] == "That directory is not there."
    inside = os.path.join(app.cwd, "oceanval_matchups", "point")
    assert "outside oceanval_matchups" in _save(app, directory=inside, name="x")["error"]
    assert not os.path.exists(os.path.join(inside, "x.csv"))
    # nor by way of a link into it
    os.symlink(inside, tmp_path / "link")
    assert "outside oceanval_matchups" in _save(app, directory=str(tmp_path / "link"), name="x")["error"]
    none = "There are no matchups in those months and that area."
    assert _save(app, lon=[100, 120], directory=str(tmp_path), name="x")["error"] == none
    assert _save(app, months=[], directory=str(tmp_path), name="x")["error"] == none
    assert _save(app, key="nothing/here/all", directory=str(tmp_path), name="x")["error"] == "That matchup is not there."
    locked = tmp_path / "locked"
    locked.mkdir(mode=0o500)
    try:
        assert _save(app, directory=str(locked), name="x")["error"].startswith("The file could not be saved:")
    finally:
        locked.chmod(0o700)
    assert not list(tmp_path.rglob("*.csv"))


def test_the_csv_files_are_listed_only_to_save_one(app, tmp_path):
    for name in ("b.csv", "A.csv", "c.txt"):
        (tmp_path / name).write_text("")
    found = get_json(app, "/api/browse", path=str(tmp_path), csv="1")[1]
    assert found["csv_list"] == [{"name": "A.csv"}, {"name": "b.csv"}] and found["csv_more"] == 0 and found["csv_files"] == 2
    found = get_json(app, "/api/browse", path=str(tmp_path))[1]
    assert "csv_list" not in found and found["csv_files"] == 2
