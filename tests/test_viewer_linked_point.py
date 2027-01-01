"""The plots of a place on the viewer's linked maps, over HTTP (oceanval.viewer_linked_point): every simulation is in every
plot, at its own cell, times and depths. What they should show is worked out from the files with xarray and numpy."""

import json
import os

import numpy as np
import pytest
import xarray as xr
from test_app import get_json, leftover_dir, post  # noqa: F401 (leftover_dir is autouse)
from test_matchup_viewer import _sources
from test_viewer_app import app  # noqa: F401 (a fixture)
from test_viewer_linked_app import _open
from viewer_simulations import fvcom_months, nemo_cells, nemo_column

from oceanval.sim_compare import COLOURS

LON, LAT = 1.0, 51.0
DEPTHS = (1, 10, 40, 100)


def run(folder, months=24, first=0, step=1.0, depths=DEPTHS, units="degC", offset=0.0, daily=False, bed=None, land=(), name="thetao",
        dims=("time", "lev", "lat", "lon"), depth_units="m", missing=()):
    """A simulation of one file, on a regular grid with 1°E, 51°N in a cell of its own, of 30-day months from January 2000: a seasonal cycle and
    a trend that fall with depth, and rise eastwards. bed: how deep the sea is; land: the columns with none; missing: the times that are all land."""
    os.makedirs(folder, exist_ok=True)
    lon, lat = np.arange(-9, 10, step * 2), np.arange(41, 60, step * 2)
    z = np.array(depths, dtype="float64")
    days = np.arange(30 * first + 0.5, 30 * (first + months)) if daily else 30 * np.arange(first, first + months) + 15.0
    year = days / 360
    fall = np.exp(-z / 40)
    column = (12 + offset + 0.5 * year)[:, None] - z / 20 + 4 * np.sin(2 * np.pi * (year - 0.3))[:, None] * fall
    if daily:
        column = column + np.sin(days * 1.3)[:, None] * fall
    values = column[:, :, None, None] + lon / 10 - lat[:, None] / 50
    if units == "K":
        values = values + 273.15
    if bed is not None:
        values[:, z > bed] = np.nan
    for x, y in land:
        values[:, :, np.abs(lat - y).argmin(), np.abs(lon - x).argmin()] = np.nan
    values[list(missing)] = np.nan
    scale = 100 if depth_units == "centimeters" else 1
    xr.Dataset(
        {name: (dims, values.astype("float32"), {"units": units, "long_name": "Potential temperature"})},
        coords={
            "time": ("time", days, {"units": "days since 2000-01-01", "calendar": "360_day"}),
            "lev": ("lev", z * scale, {"units": depth_units, "positive": "down", "axis": "Z"}),
            "lat": ("lat", lat.astype("float64"), {"units": "degrees_north"}),
            "lon": ("lon", lon.astype("float64"), {"units": "degrees_east"}),
        },
    ).to_netcdf(os.path.join(folder, "model.nc"), encoding={name: {"_FillValue": 1e20}})
    return str(folder)


def cell(folder, name="thetao", lon=LON, lat=LAT, kelvin=False):
    """The values of the file (times by depths) in the cell there."""
    with xr.open_dataset(os.path.join(folder, "model.nc"), decode_times=xr.coders.CFDatetimeCoder(use_cftime=True)) as ds:
        found = ds[name].sel(lon=lon, lat=lat, method="nearest").load()
    return found - 273.15 if kelvin else found


def ask(app, numbers, **query):
    """The maps of a request: numbers is {panel: what is asked of its map}, or how many there are; changes of each by name."""
    maps = numbers if isinstance(numbers, dict) else {number: {} for number in range(1, numbers + 1)}
    labels = "abcd"
    asked = [
        {"viewer": number, "label": labels[number - 1], "stream": 0, "vars": ["thetao"], "step": 0, "level": 0, "colour": number - 1,
         "first": "", "last": "", **one} for number, one in maps.items()
    ]
    return {"maps": json.dumps(asked), **query}


def click(app, numbers, lon=LON, lat=LAT, **query):
    return get_json(app, "/api/viewer/linked/point", **ask(app, numbers, x=lon, y=lat, **{"of": 1, **query}))[1]


def plot(app, kind, found, numbers, difference=(1, 2), **query):
    """A plot, asked for until all of it is read: ({name: its data}, the reply)."""
    seen = ""
    for _ in range(300):
        reply = get_json(app, "/api/viewer/linked/point/plot", **{
            **ask(app, numbers), "kind": kind, "cell": json.dumps(found["cell"]), "ref": found["ref"], "level": found["level"],
            "page": "p", "seen": seen, "difference": json.dumps(list(difference)) if difference else "", **query,
        })[1]
        assert reply["ok"], reply
        if reply["complete"]:
            assert reply["error"] is None, reply
            return _sources(reply["item"]) if reply["item"] else {}, reply
        seen = reply["seen"]
    raise AssertionError("the plot was never complete")


def figures(item):
    """The names of the panels, their titles, what is in the legends and the colours of the lines."""
    text = json.dumps(item)
    found = {"text": text, "lines": []}

    def walk(node):
        if isinstance(node, dict):
            if node.get("name") == "Line" and isinstance(node.get("attributes"), dict):
                colour = node["attributes"].get("line_color")
                found["lines"].append(colour.get("value") if isinstance(colour, dict) else colour)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(item)
    # (a line is there more than once: as it is, and as it is while another is pointed at)
    found["lines"] = list(dict.fromkeys(found["lines"]))
    return found


def months_of(values):
    """{(year, month): the mean} of a series with cftime times."""
    grouped = {}
    for when, value in zip(values.time.values, values.values):
        if np.isfinite(value):
            grouped.setdefault((when.year, when.month), []).append(float(value))
    return {key: float(np.mean(all_)) for key, all_ in grouped.items()}


ALL = ["series", "seasonal", "monthyear", "profile", "meanprofile", "depths", "section"]


@pytest.fixture
def two(app, tmp_path):
    """b is a year later than a, in kelvin, on a coarser grid, with other depths."""
    a = run(tmp_path / "a", months=36)
    b = run(tmp_path / "b", months=36, first=12, step=2.0, units="K", offset=1.5, depths=(2, 25, 90))
    _open(app, a, b)
    return a, b


def test_a_click_finds_every_cell(app, two):
    a, b = two
    found = click(app, {1: {"step": 12}, 2: {"step": 0}})
    assert found["ok"] and found["found"] and [one["kind"] for one in found["plots"]] == ALL
    # each its own cell, and a ring on each map
    assert set(found["cell"]) == {"1", "2"} == set(found["mark"])
    assert found["mark"]["1"] == [1, 51]
    with xr.open_dataset(os.path.join(b, "model.nc"), decode_times=False) as ds:
        assert found["mark"]["2"] == [float(ds.lon.sel(lon=1, method="nearest")), float(ds.lat.sel(lat=51, method="nearest"))]
    ours, theirs = float(cell(a)[12, 0]), float(cell(b, kelvin=True)[0, 0])
    said = {one["name"]: one["text"].split(" ")[0] for one in found["value"]}
    assert float(said["a"]) == pytest.approx(ours, rel=1e-5) and float(said["b"]) == pytest.approx(theirs, rel=1e-4)
    assert found["units"] == "degC" and found["title"] == "Potential temperature" and found["ref"] == 1


def test_lines_of_both_over_time(app, two):
    a, b = two
    now = {1: {"step": 12}, 2: {"step": 0}}
    found = click(app, now)
    drawn, reply = plot(app, "series", found, now)
    ours, theirs = cell(a)[:, 0], cell(b, kelvin=True)[:, 0]
    # each at its own times
    for key, line in (("1", ours), ("2", theirs)):
        np.testing.assert_allclose(drawn[f"pt-drawn-{key}"]["y"], line.values, rtol=1e-4)
    assert drawn["pt-drawn-2"]["x"][0] == pytest.approx(drawn["pt-drawn-1"]["x"][12])
    # the tooltip has the months of both, one of which each has alone for a year
    line = drawn["pt-line"]
    np.testing.assert_allclose(line["v1"], np.r_[ours.values, np.full(12, np.nan)], rtol=1e-5)
    np.testing.assert_allclose(line["v2"], np.r_[np.full(12, np.nan), theirs.values], rtol=1e-4)
    shown = figures(reply["item"])
    assert shown["lines"][:2] == COLOURS[:2] and "b is converted from K to degC." in reply["notes"]
    # the seasonal cycle is of the two years they share, and says so
    drawn, reply = plot(app, "seasonal", found, now)
    assert "Averaged over 2001 to 2002, which both have." in reply["notes"]
    for key, line in (("1", ours), ("2", theirs)):
        means = months_of(line)
        means = {when: mean for when, mean in means.items() if when[0] in (2001, 2002)}
        for month in range(1, 13):
            these = [means[year, month] for year in (2001, 2002)]
            assert drawn["pt-line"][key][month - 1] == pytest.approx(np.mean(these), rel=1e-4)
            edge = np.array(drawn[f"pt-band-{key}"]["across"][0])
            assert edge[month - 1] == pytest.approx(min(these), rel=1e-4) and edge[-month] == pytest.approx(max(these), rel=1e-4)


def test_lines_of_both_down_the_water(app, two):
    a, b = two
    now = {1: {"step": 20}, 2: {"step": 8}}
    found = click(app, now)
    drawn, _ = plot(app, "profile", found, now)
    for key, values, depths in (("1", cell(a)[20], DEPTHS), ("2", cell(b, kelvin=True)[8], (2, 25, 90))):
        np.testing.assert_allclose(drawn[f"pt-drawn-{key}"]["x"], values.values, rtol=1e-4)
        np.testing.assert_allclose(drawn[f"pt-drawn-{key}"]["y"], depths)
    drawn, reply = plot(app, "meanprofile", found, now)
    assert "Averaged over 2001 to 2002, which both have." in reply["notes"]
    np.testing.assert_allclose(drawn["pt-drawn-1"]["x"], cell(a)[12:].values.mean(axis=0), rtol=1e-4)
    np.testing.assert_allclose(drawn["pt-drawn-2"]["x"], cell(b, kelvin=True)[:24].values.mean(axis=0), rtol=1e-4)


def test_a_panel_for_each_depth(app, two):
    a, b = two
    now = {1: {"step": 12}, 2: {"step": 0}}
    drawn, reply = plot(app, "depths", click(app, now), now, depths="0,2,3")
    assert reply["chosen"] == [0, 2, 3] and [one["text"] for one in reply["depths"]] == ["1 m", "10 m", "40 m", "100 m"]
    # the other's nearest: 2 m is the surface of both, 25 m that to 40 m, and 90 m to 100 m
    for number, (ours, theirs) in enumerate(((0, 0), (2, 1), (3, 2))):
        np.testing.assert_allclose(drawn[f"pt-drawn-1-{number}"]["y"], cell(a)[:, ours].values, rtol=1e-4)
        np.testing.assert_allclose(drawn[f"pt-drawn-2-{number}"]["y"], cell(b, kelvin=True)[:, theirs].values, rtol=1e-4)
    text = figures(reply["item"])["text"]
    assert '"40 m (b 25 m)"' in text and '"100 m (b 90 m)"' in text and '"1 m"' in text
    # and of one depth the legend says it
    _, reply = plot(app, "series", click(app, now), now, level=2)
    assert '"b (25 m)"' in figures(reply["item"])["text"] and reply["level"] == 2


def test_heatmaps_of_both_and_their_difference(app, two):
    a, b = two
    now = {1: {"step": 12}, 2: {"step": 0}}
    found = click(app, now)
    ours, theirs = cell(a), cell(b, kelvin=True)
    drawn, reply = plot(app, "monthyear", found, now)
    means = [months_of(ours[:, 0]), months_of(theirs[:, 0])]
    for key, one in zip("12", means):
        cells = drawn[f"pt-cells-{key}"]
        got = {(round(left + 0.5), round(top + 0.5)): value for left, top, value in zip(cells["left"], cells["top"], cells["value"])}
        assert got == pytest.approx(one, rel=1e-4)
    less = drawn["pt-cells-difference"]
    got = {(round(left + 0.5), round(top + 0.5)): value for left, top, value in zip(less["left"], less["top"], less["value"])}
    assert got == pytest.approx({when: means[0][when] - means[1][when] for when in means[0] if when in means[1]}, abs=1e-3)
    # one scale for the two, and one about 0 for the difference
    assert reply["clim"] == pytest.approx([min(map(min, (one.values() for one in means))), max(map(max, (one.values() for one in means)))], rel=1e-4)
    text = figures(reply["item"])["text"]
    assert '"a minus b"' in text and text.count('"pt-colours-difference"') == 1

    drawn, reply = plot(app, "section", found, now)
    for key, one in (("1", ours), ("2", theirs)):
        np.testing.assert_allclose(np.sort(drawn[f"pt-cells-{key}"]["value"]), np.sort(one.values.ravel()), rtol=1e-4)
    # the finer in depth is interpolated to the coarser's
    wanted = np.array([np.interp([2, 25, 90], DEPTHS, row) for row in ours[12:].values]) - theirs[:24].values
    np.testing.assert_allclose(np.sort(drawn["pt-cells-difference"]["value"]), np.sort(wanted.ravel()), atol=1e-3)
    assert "For the difference, a is interpolated to the depths of b." in reply["notes"]
    # the other way round it is the other sign
    turned, reply = plot(app, "section", found, now, difference=(2, 1))
    np.testing.assert_allclose(np.sort(turned["pt-cells-difference"]["value"]), np.sort(-wanted.ravel()), atol=1e-3)
    assert '"b minus a"' in figures(reply["item"])["text"]


def test_daily_and_monthly_share_an_axis(app, tmp_path):
    a, b = run(tmp_path / "a", months=12), run(tmp_path / "b", months=12, daily=True, offset=1)
    _open(app, a, b)
    found = click(app, 2)
    drawn, _ = plot(app, "series", found, 2)
    np.testing.assert_allclose(drawn["pt-drawn-1"]["y"], cell(a)[:, 0].values, rtol=1e-5)
    np.testing.assert_allclose(drawn["pt-drawn-2"]["y"], cell(b)[:, 0].values, rtol=1e-5)
    # the tooltip has every day, and the monthly value of the month it is in
    monthly = drawn["pt-line"]["v1"]
    assert len(monthly) == 360 and np.isfinite(monthly).all()
    np.testing.assert_allclose(monthly[40:50], cell(a)[1, 0], rtol=1e-5)
    # their months' means can be subtracted, but not their times
    drawn, _ = plot(app, "monthyear", found, 2)
    wanted = {when: mean - months_of(cell(b)[:, 0])[when] for when, mean in months_of(cell(a)[:, 0]).items()}
    np.testing.assert_allclose(np.sort(drawn["pt-cells-difference"]["value"]), np.sort(list(wanted.values())), atol=1e-3)
    drawn, reply = plot(app, "section", found, 2)
    assert "pt-cells-difference" not in drawn and {"pt-cells-1", "pt-cells-2"} <= set(drawn)
    assert "a is monthly and b is daily, so there is no difference to show." in reply["notes"]


def test_no_years_in_common(app, tmp_path):
    a, b = run(tmp_path / "a"), run(tmp_path / "b", first=48, offset=1)
    _open(app, a, b)
    # (b has no map at this time, but it has the place)
    now = {1: {}, 2: {"absent": True}}
    found = click(app, now)
    assert set(found["cell"]) == {"1", "2"} and found["value"][1] == {"name": "b", "text": "no output for this time"}
    drawn, reply = plot(app, "seasonal", found, now)
    assert "No year is in both, so each is averaged over its own: a over 2000 to 2001 and b over 2004 to 2005." in reply["notes"]
    for key, folder in (("1", a), ("2", b)):
        means = months_of(cell(folder)[:, 0])
        first = min(year for year, _ in means)
        np.testing.assert_allclose(
            drawn["pt-line"][key], [(means[first, month] + means[first + 1, month]) / 2 for month in range(1, 13)], rtol=1e-5,
        )
    for kind, said in (("monthyear", "There is no month that both have"), ("section", "There is no time that both have")):
        drawn, reply = plot(app, kind, found, now)
        assert "pt-cells-difference" not in drawn and {"pt-cells-1", "pt-cells-2"} <= set(drawn)
        assert f"{said}, so there is no difference to show." in reply["notes"]


# ---- a single year, or months of no year, beside others: matched by the month (the page says which: "by_month") ----

SAID = "b has one year only (1995), so its months are matched with every year of a."


def dated(folder, times, calendar="standard", depths=DEPTHS, offset=0.0, months=None):
    """A simulation whose times are ISO texts of a calendar, or the months given, which have no year."""
    os.makedirs(folder, exist_ok=True)
    lon, lat, z = np.arange(-9, 10, 2.0), np.arange(41, 60, 2.0), np.array(depths, dtype="float64")
    if months is None:
        when = xr.date_range(times[0], times[1], freq=times[2], calendar=calendar, use_cftime=True)
        place = np.array([12 * (one.year - 2000) + one.month + one.day / 31 for one in when])
    else:
        when, place = np.array(months), np.array(months, dtype="float64")
    column = 10 + offset + 0.01 * place[:, None] - z / 20 + 4 * np.sin(place[:, None] * np.pi / 6) * np.exp(-z / 40)
    values = column[:, :, None, None] + lon / 10 - lat[:, None] / 50
    name = "time" if months is None else "month"
    xr.Dataset(
        {"thetao": ((name, "lev", "lat", "lon"), values.astype("float32"), {"units": "degC", "long_name": "Potential temperature"})},
        coords={
            name: (name, when, {} if months is None else {"units": "months"}), "lev": ("lev", z, {"units": "m", "positive": "down", "axis": "Z"}),
            "lat": ("lat", lat, {"units": "degrees_north"}), "lon": ("lon", lon, {"units": "degrees_east"}),
        },
    ).to_netcdf(os.path.join(folder, "model.nc"))
    return str(folder)


def column(folder):
    """{(year, month, day) of a file with dates, or its month: the values at each depth} there."""
    with xr.open_dataset(os.path.join(folder, "model.nc"), decode_times=xr.coders.CFDatetimeCoder(use_cftime=True)) as ds:
        found = ds["thetao"].sel(lon=LON, lat=LAT, method="nearest").load()
    if "month" in found.dims:
        return {int(month): values for month, values in zip(found.month.values, found.values)}
    return {(when.year, when.month, when.day): values for when, values in zip(found.time.values, found.values)}


def monthly_means(values):
    """{(year, month): the mean of each depth} of what column gives."""
    kept = {}
    for (year, month, _), one in values.items():
        kept.setdefault((year, month), []).append(one.astype("float64"))
    return {when: np.mean(all_, axis=0) for when, all_ in kept.items()}


def cells(drawn, key):
    """{(what the time is called, what the depth is): the value} of a panel of depth and time."""
    source = drawn[f"pt-cells-{key}"]
    return {(when, depth): value for when, depth, value in zip(source["when"], source["depth"], np.asarray(source["value"], dtype="float64"))}


BY = {1: {}, 2: {"by_month": SAID}}


@pytest.mark.parametrize("no_year", [False, True])
def test_a_single_year_is_in_every_year_of_the_other(app, tmp_path, no_year):
    a = dated(tmp_path / "a", ("2000-01-16", "2002-12-20", "MS"))
    b = dated(tmp_path / "b", None, months=range(1, 13), offset=2) if no_year else dated(tmp_path / "b", ("1995-01-01", "1995-12-20", "MS"), offset=2)
    _open(app, a, b)
    ours, theirs = column(a), {(when if no_year else when[1]): values for when, values in column(b).items()}
    found = click(app, BY)
    assert found["plots"] and [one["kind"] for one in found["plots"]] == ALL
    drawn, reply = plot(app, "series", found, BY)
    np.testing.assert_allclose(drawn["pt-drawn-1"]["y"], [values[0] for values in ours.values()], rtol=1e-5)
    # (from the first month of a to its last: February 2000 to December 2002)
    months = [(year, month) for year in (2000, 2001, 2002) for month in range(1, 13)][1:]
    assert list(ours) == [(year, month, 1) for year, month in months]
    np.testing.assert_allclose(drawn["pt-drawn-2"]["y"], [theirs[month][0] for _, month in months], rtol=1e-5)
    day = 16 if no_year else 1
    wanted = np.array([f"{year}-{month:02d}-{day:02d}" for year, month in months], dtype="datetime64[ms]").astype("int64")
    np.testing.assert_allclose(drawn["pt-drawn-2"]["x"], wanted)
    assert reply["notes"][0] == SAID
    # the tooltip has both in each month
    assert np.isfinite(drawn["pt-line"]["v1"]).all() and np.isfinite(drawn["pt-line"]["v2"]).all() and len(drawn["pt-line"]["v2"]) == 35
    # several depths, each with its own
    drawn, _ = plot(app, "depths", found, BY, depths="0,2")
    for number, level in enumerate((0, 2)):
        np.testing.assert_allclose(drawn[f"pt-drawn-2-{number}"]["y"], [theirs[month][level] for _, month in months], rtol=1e-5)
    # month by year, and the difference in every one of them
    drawn, reply = plot(app, "monthyear", found, BY)
    less = [ours[year, month, 1][0] - theirs[month][0] for year, month in months]
    np.testing.assert_allclose(np.sort(drawn["pt-cells-difference"]["value"]), np.sort(less), atol=1e-4)
    assert len(drawn["pt-cells-2"]["value"]) == 35 and SAID in reply["notes"]
    # depth and time
    drawn, _ = plot(app, "section", found, BY)
    shown = cells(drawn, "difference")
    assert len(shown) == 35 * 4
    for (when, depth), value in shown.items():
        year, month = int(when[:4]), int(when[5:7])
        level = DEPTHS.index(int(depth.split()[0]))
        assert value == pytest.approx(ours[year, month, 1][level] - theirs[month][level], abs=1e-4)


def test_a_single_year_and_the_average_of_the_other(app, tmp_path):
    a, b = dated(tmp_path / "a", ("2000-01-01", "2002-12-20", "MS")), dated(tmp_path / "b", ("1995-01-01", "1995-03-20", "MS"), offset=2)
    _open(app, a, b)
    ours, theirs = column(a), column(b)
    found = click(app, BY)
    # each month of the year is the mean of all of a's, and what b has
    drawn, reply = plot(app, "seasonal", found, BY)
    np.testing.assert_allclose(drawn["pt-line"]["1"], [np.mean([ours[year, month, 1][0] for year in (2000, 2001, 2002)]) for month in range(1, 13)], rtol=1e-5)
    line = np.array(drawn["pt-line"]["2"], dtype="float64")
    np.testing.assert_allclose(line[:3], [theirs[1995, month, 1][0] for month in (1, 2, 3)], rtol=1e-5)
    assert np.isnan(line[3:]).all() and reply["notes"] == [SAID]
    # the mean down the water is of the months that both have
    drawn, reply = plot(app, "meanprofile", found, BY)
    np.testing.assert_allclose(drawn["pt-drawn-1"]["x"], np.mean([ours[year, month, 1] for year in (2000, 2001, 2002) for month in (1, 2, 3)], axis=0), rtol=1e-5)
    np.testing.assert_allclose(drawn["pt-drawn-2"]["x"], np.mean([theirs[1995, month, 1] for month in (1, 2, 3)], axis=0), rtol=1e-5)
    assert reply["notes"] == [SAID, "Averaged over January to March, the months both have."]


def test_a_year_from_july_to_june(app, tmp_path):
    a, b = dated(tmp_path / "a", ("2000-01-01", "2001-12-20", "MS")), dated(tmp_path / "b", ("1995-07-01", "1996-06-20", "MS"), offset=2)
    _open(app, a, b)
    theirs = {month: values for (_, month, _), values in column(b).items()}
    drawn, _ = plot(app, "series", click(app, BY), BY)
    np.testing.assert_allclose(drawn["pt-drawn-2"]["y"], [theirs[month][0] for _ in range(2) for month in range(1, 13)], rtol=1e-5)
    assert (np.diff(drawn["pt-drawn-2"]["x"]) > 0).all()


@pytest.mark.parametrize("daily", ["a", "b"])
def test_days_beside_a_month(app, tmp_path, daily):
    """a has several years and b one: one is daily and the other monthly."""
    often = {"a": "MS", "b": "MS", daily: "D"}
    a, b = dated(tmp_path / "a", ("2001-01-01", "2002-12-31", often["a"])), dated(tmp_path / "b", ("1995-01-01", "1995-12-31", often["b"]), offset=2)
    _open(app, a, b)
    ours, theirs = column(a), column(b)
    found = click(app, BY)
    drawn, reply = plot(app, "section", found, BY)
    shown = cells(drawn, "difference") if "value" in drawn["pt-cells-difference"] else None
    if daily == "b":
        # the mean of the days of each month of b
        means = {month: values for (_, month), values in monthly_means(theirs).items()}
        assert len(shown) == 24 * 4 and "For the difference, b is averaged over each month." in reply["notes"]
        for (when, depth), value in shown.items():
            level = DEPTHS.index(int(depth.split()[0]))
            assert value == pytest.approx(ours[int(when[:4]), int(when[5:7]), 1][level] - means[int(when[5:7])][level], abs=1e-4)
        # b's days are in both years
        drawn, _ = plot(app, "series", found, BY)
        np.testing.assert_allclose(drawn["pt-drawn-2"]["y"], [values[0] for values in theirs.values()] * 2, rtol=1e-5)
    else:
        # each day of a less the month of b that it is in
        wanted = [values[level] - theirs[1995, when[1], 1][level] for when, values in ours.items() for level in range(4)]
        got = list(shown.values()) if shown else np.array(drawn["pt-cells-difference"]["image"], dtype="float64").ravel()
        assert np.nanmin(got) == pytest.approx(min(wanted), abs=1e-3) and np.nanmax(got) == pytest.approx(max(wanted), abs=1e-3)
        if shown:
            assert sorted(got) == pytest.approx(sorted(wanted), abs=1e-3)
    # the months' means can be subtracted either way
    drawn, _ = plot(app, "monthyear", found, BY)
    first, second = monthly_means(ours), {month: values for (_, month), values in monthly_means(theirs).items()}
    np.testing.assert_allclose(
        np.sort(drawn["pt-cells-difference"]["value"]), np.sort([values[0] - second[month][0] for (_, month), values in first.items()]), atol=1e-4,
    )


@pytest.mark.parametrize("leap", ["a", "b"])
def test_the_29th_of_february(app, tmp_path, leap):
    """Days beside days: 29 February is beside the 28th of a year without one, and left out of a year that has none."""
    years = {"a": (2004, 2005) if leap == "a" else (2001, 2002), "b": (1995, 1995) if leap == "a" else (1996, 1996)}
    a, b = (dated(tmp_path / name, (f"{years[name][0]}-02-20", f"{years[name][1]}-03-10", "D"), offset=2 * (name == "b")) for name in "ab")
    _open(app, a, b)
    ours, theirs = column(a), {when[1:]: values for when, values in column(b).items()}
    drawn, _ = plot(app, "section", click(app, BY), BY)
    shown = cells(drawn, "difference")
    if leap == "a":
        assert shown["2004-02-29", "1 m"] == pytest.approx(ours[2004, 2, 29][0] - theirs[2, 28][0], abs=1e-4)
    assert not any("2005-02-29" in when or "2001-02-29" in when for when, _ in shown)
    for day, year in ((28, years["a"][0]), (1, years["a"][1])):
        month = 2 if day == 28 else 3
        assert shown[f"{year}-{month:02d}-{day:02d}", "1 m"] == pytest.approx(ours[year, month, day][0] - theirs[month, day][0], abs=1e-4)


def test_a_calendar_of_30_day_months(app, tmp_path):
    a = dated(tmp_path / "a", ("2001-01-01", "2002-12-30", "D"), calendar="360_day")
    b = dated(tmp_path / "b", ("1995-01-01", "1995-12-30", "D"), calendar="360_day", offset=2)
    _open(app, a, b)
    theirs = [values[0] for values in column(b).values()]
    drawn, _ = plot(app, "series", click(app, BY), BY)
    # (with no gap at the end of any month)
    np.testing.assert_allclose(drawn["pt-drawn-2"]["y"], theirs * 2, rtol=1e-5)
    np.testing.assert_allclose(drawn["pt-drawn-2"]["x"], drawn["pt-drawn-1"]["x"])
    assert len(theirs) == 360 and (np.diff(drawn["pt-drawn-2"]["x"]) > 0).all()


def test_two_with_a_single_year(app, tmp_path):
    a, b = dated(tmp_path / "a", ("1979-01-01", "1979-12-20", "MS")), dated(tmp_path / "b", ("2017-01-01", "2017-12-20", "MS"), offset=2)
    _open(app, a, b)
    ours, theirs = column(a), column(b)
    found = click(app, BY)
    drawn, _ = plot(app, "series", found, BY)
    np.testing.assert_allclose(drawn["pt-drawn-2"]["x"], drawn["pt-drawn-1"]["x"])
    drawn, _ = plot(app, "section", found, BY)
    np.testing.assert_allclose(
        np.sort(drawn["pt-cells-difference"]["value"]),
        np.sort(np.concatenate([ours[1979, month, 1].astype("float64") - theirs[2017, month, 1] for month in range(1, 13)])), atol=1e-4,
    )


def test_one_with_no_times_does_not_stop_the_other(app, tmp_path):
    a, b = dated(tmp_path / "a", ("2000-01-01", "2001-12-20", "MS")), dated(tmp_path / "b", ("2000-01-01", "2001-12-20", "MS"))
    with xr.open_dataset(f"{b}/model.nc", decode_times=False) as ds:
        ds.isel(time=slice(0, 0)).load().to_netcdf(f"{b}/none.nc", unlimited_dims=["time"])
    os.remove(f"{b}/model.nc")
    _open(app, a, b)
    found = click(app, {1: {}, 2: {}})
    assert found["ok"] and list(found["cell"]) == ["1"] and found["ref"] == 1
    drawn, reply = plot(app, "series", found, {1: {}, 2: {}})
    np.testing.assert_allclose(drawn["pt-drawn-1"]["y"], [values[0] for values in column(a).values()], rtol=1e-5)
    assert reply["notes"] == ["b has no data there."]


def test_a_single_year_beside_one_that_is_not_shown(app, tmp_path):
    """a has one level, so it is not in a plot of depth and time: b is in its own year, and is not said to be in a's."""
    a, b = dated(tmp_path / "a", ("2000-01-01", "2001-12-20", "MS"), depths=(1,)), dated(tmp_path / "b", ("1995-01-01", "1995-12-20", "MS"), offset=2)
    _open(app, a, b)
    drawn, reply = plot(app, "section", click(app, BY), BY)
    assert {when[:4] for when in drawn["pt-cells-2"]["when"]} == {"1995"} and len(drawn["pt-cells-2"]["value"]) == 12 * 4
    assert reply["notes"] == ["a has only one level, so it is not shown."]


def test_a_single_year_in_the_years_chosen(app, tmp_path):
    """With 2001 typed as the first and last year, the single year is in 2001 alone, and beside the average of 2001."""
    a, b = dated(tmp_path / "a", ("2000-01-01", "2002-12-20", "MS")), dated(tmp_path / "b", ("1995-01-01", "1995-12-20", "MS"), offset=2)
    _open(app, a, b)
    ours, theirs = column(a), column(b)
    asked = {1: {"first": 12, "last": 23}, 2: BY[2]}
    found = click(app, asked)
    drawn, _ = plot(app, "series", found, asked)
    np.testing.assert_allclose(drawn["pt-drawn-1"]["y"], [ours[2001, month, 1][0] for month in range(1, 13)], rtol=1e-5)
    np.testing.assert_allclose(drawn["pt-drawn-2"]["y"], [theirs[1995, month, 1][0] for month in range(1, 13)], rtol=1e-5)
    drawn, _ = plot(app, "section", found, asked)
    assert {when[:4] for name in ("pt-cells-1", "pt-cells-2", "pt-cells-difference") for when in drawn[name]["when"]} == {"2001"}
    drawn, reply = plot(app, "meanprofile", found, asked)
    np.testing.assert_allclose(drawn["pt-drawn-1"]["x"], np.mean([ours[2001, month, 1] for month in range(1, 13)], axis=0), rtol=1e-5)
    np.testing.assert_allclose(drawn["pt-drawn-2"]["x"], np.mean([theirs[1995, month, 1] for month in range(1, 13)], axis=0), rtol=1e-5)
    assert reply["notes"] == [SAID]


def test_a_single_year_beside_two_others(app, tmp_path):
    """b's months are in the years of both a and c, whose averages are of the years that those two have."""
    a, b = dated(tmp_path / "a", ("2000-01-01", "2002-12-20", "MS")), dated(tmp_path / "b", ("1995-01-01", "1995-12-20", "MS"), offset=2)
    c = dated(tmp_path / "c", ("2001-01-01", "2004-12-20", "MS"), offset=1)
    _open(app, a, b, c)
    now = {**BY, 3: {}}
    ours, theirs, others = (column(folder) for folder in (a, b, c))
    found = click(app, now)
    drawn, _ = plot(app, "series", found, now, difference=None)
    np.testing.assert_allclose(drawn["pt-drawn-2"]["y"], [theirs[1995, month, 1][0] for _ in range(5) for month in range(1, 13)], rtol=1e-5)
    drawn, reply = plot(app, "seasonal", found, now, difference=None)
    for key, values in (("1", ours), ("3", others)):
        np.testing.assert_allclose(drawn["pt-line"][key], [np.mean([values[year, month, 1][0] for year in (2001, 2002)]) for month in range(1, 13)], rtol=1e-5)
    np.testing.assert_allclose(drawn["pt-line"]["2"], [theirs[1995, month, 1][0] for month in range(1, 13)], rtol=1e-5)
    assert "a and c are averaged over 2001 to 2002, which both have." in reply["notes"] and reply["notes"][0] == SAID


def test_the_years_chosen(app, tmp_path):
    a, b = run(tmp_path / "a", months=36), run(tmp_path / "b", months=36, offset=1)
    _open(app, a, b)
    now = {1: {"first": 12, "last": 23}, 2: {"first": 12, "last": 23}}
    found = click(app, now)
    drawn, _ = plot(app, "series", found, now)
    np.testing.assert_allclose(drawn["pt-drawn-2"]["y"], cell(b)[12:24, 0].values, rtol=1e-5)
    drawn, _ = plot(app, "meanprofile", found, now)
    np.testing.assert_allclose(drawn["pt-drawn-2"]["x"], cell(b)[12:24].values.mean(axis=0), rtol=1e-5)


def test_a_shallower_sea(app, tmp_path):
    a, b = run(tmp_path / "a"), run(tmp_path / "b", offset=1, bed=20)
    _open(app, a, b)
    found = click(app, 2)
    drawn, _ = plot(app, "profile", found, 2)
    np.testing.assert_allclose(drawn["pt-drawn-2"]["y"], [1, 10])
    # at 100 m b is left out, and it is said; at 10 m it is there
    drawn, reply = plot(app, "series", found, 2, level=3)
    assert "pt-drawn-2" not in drawn and reply["notes"] == ["b is not as deep there, so it is not shown."]
    drawn, reply = plot(app, "series", found, 2, level=1)
    np.testing.assert_allclose(drawn["pt-drawn-2"]["y"], cell(b)[:, 1].values, rtol=1e-5)
    drawn, reply = plot(app, "depths", found, 2, depths="0,2,3")
    assert "b is not as deep there, so it is not shown at 40 m and 100 m." in reply["notes"]
    assert np.isnan(drawn["pt-line-1"]["v2"]).all() if "v2" in drawn["pt-line-1"] else True
    # there is no difference below the shallower's sea bed
    drawn, _ = plot(app, "section", found, 2)
    np.testing.assert_allclose(drawn["pt-cells-difference"]["value"], -1, atol=1e-4)
    assert len(drawn["pt-cells-difference"]["value"]) == 24 * 2


def test_land_in_one_and_in_both(app, tmp_path):
    a, b = run(tmp_path / "a", land=[(5, 45)]), run(tmp_path / "b", land=[(LON, LAT), (5, 45)])
    _open(app, a, b)
    found = click(app, 2)
    assert list(found["cell"]) == ["1"] == list(found["mark"]) and found["value"][1] == {"name": "b", "text": "no data there"}
    drawn, reply = plot(app, "series", found, 2)
    assert "pt-drawn-2" not in drawn and "b has no data there." in reply["notes"]
    # a click on b's map, where a alone has data, still opens the plots
    assert click(app, {2: {}, 1: {}}, of=2)["found"]
    assert click(app, 2, lon=5, lat=45) == {"ok": True, "found": False, "text": "There is no data there."}


def test_no_value_at_this_time(app, tmp_path):
    a, b = run(tmp_path / "a"), run(tmp_path / "b", missing=(3,))
    _open(app, a, b)
    now = {1: {"step": 3}, 2: {"step": 3}}
    found = click(app, now)
    assert set(found["cell"]) == {"1", "2"}
    drawn, reply = plot(app, "profile", found, now)
    assert np.isfinite(drawn["pt-line"]["1"]).all() and "b has no data at this time." in reply["notes"]


def test_three_have_no_difference(app, tmp_path):
    folders = [run(tmp_path / name, offset=offset) for name, offset in (("a", 0), ("b", 1), ("c", 3))]
    _open(app, *folders)
    found = click(app, 3)
    drawn, reply = plot(app, "series", found, 3, difference=None)
    for key, folder in zip("123", folders):
        np.testing.assert_allclose(drawn[f"pt-drawn-{key}"]["y"], cell(folder)[:, 0].values, rtol=1e-5)
    assert figures(reply["item"])["lines"][:3] == COLOURS[:3]
    for kind in ("monthyear", "section"):
        drawn, _ = plot(app, kind, found, 3, difference=None)
        assert {name for name in drawn if name.startswith("pt-cells")} == {"pt-cells-1", "pt-cells-2", "pt-cells-3"}
    # the lead's map is not one of those shown (the two compared are others): it is not in the plots, but its units are
    aside = {1: {"aside": True}, 2: {}, 3: {}}
    found = click(app, aside)
    drawn, _ = plot(app, "series", found, aside, difference=(2, 3))
    assert set(found["cell"]) == {"2", "3"} and "pt-drawn-1" not in drawn


def test_units_that_cannot_be_converted(app, tmp_path):
    _open(app, run(tmp_path / "a"), run(tmp_path / "b", units="mmol m-3"))
    found = click(app, 2)
    assert found["value"][1]["text"].endswith("mmol m-3")
    drawn, reply = plot(app, "series", found, 2)
    assert "pt-drawn-2" in drawn and '"b (mmol m-3)"' in figures(reply["item"])["text"]
    assert "b is in mmol m-3, which cannot be converted to degC." in reply["notes"]
    drawn, _ = plot(app, "monthyear", found, 2)
    assert "pt-cells-difference" not in drawn


def test_depths_in_centimetres_go_on_one_axis(app, tmp_path):
    a, b = run(tmp_path / "a"), run(tmp_path / "b", depth_units="centimeters", offset=1)
    _open(app, a, b)
    found = click(app, 2)
    drawn, _ = plot(app, "profile", found, 2)
    np.testing.assert_allclose(drawn["pt-drawn-2"]["y"], DEPTHS)
    drawn, _ = plot(app, "section", found, 2)
    np.testing.assert_allclose(drawn["pt-cells-difference"]["value"], -1, atol=1e-4)
    drawn, _ = plot(app, "series", found, 2, level=2)
    np.testing.assert_allclose(drawn["pt-drawn-2"]["y"], cell(b)[:, 2].values, rtol=1e-5)


def test_fvcom_beside_a_regular_grid(app, tmp_path):
    """FVCOM's layers are at depths of their own at each place, and in time."""
    fvcom = fvcom_months(str(tmp_path / "estuary"))
    with xr.open_mfdataset(sorted(str(path) for path in (tmp_path / "estuary").rglob("*.nc")), decode_times=False, combine="nested", concat_dim="time", data_vars="minimal", coords="minimal", compat="override") as ds:
        # (one inside the mesh: on its edge a click is as likely to be outside it)
        middle = np.hypot(ds.lon.values - ds.lon.values.mean(), ds.lat.values - ds.lat.values.mean())
        node = int(middle.argmin())
        lon, lat = float(ds.lon[node]), float(ds.lat[node])
        temp, zeta, h = ds.temp[:, :, node].values, ds.zeta[:, node].values, float(ds.h[node])
        shares = ds.siglay[:, node].values
    regular = str(tmp_path / "grid")
    os.makedirs(os.path.join(regular, "2012"))
    lons, lats, depths = np.arange(lon - 0.5, lon + 0.51, 0.1), np.arange(lat - 0.5, lat + 0.51, 0.1), np.array([1.0, 3.0, 5.0])
    values = np.full((12, 3, lats.size, lons.size), 20.0, dtype="float32") - depths[:, None, None].astype("float32")
    xr.Dataset(
        {"temp": (("time", "z", "lat", "lon"), values, {"units": "degrees_C", "long_name": "temperature"})},
        coords={"time": ("time", 15 + 30.0 * np.arange(12), {"units": "days since 2012-01-01"}), "z": ("z", depths, {"units": "m", "positive": "down"}),
                "lat": ("lat", lats, {"units": "degrees_north"}), "lon": ("lon", lons, {"units": "degrees_east"})},
    ).to_netcdf(os.path.join(regular, "2012", "grid.nc"))
    _open(app, fvcom, regular, ndown="1")
    maps = {number: {"vars": ["temp"]} for number in (1, 2)}
    found = click(app, maps, lon=lon, lat=lat)
    assert found["found"] and set(found["cell"]) == {"1", "2"}, found
    drawn, _ = plot(app, "profile", found, maps)
    np.testing.assert_allclose(np.sort(drawn["pt-drawn-1"]["y"]), np.sort(-shares * (h + zeta[0])), rtol=1e-3)
    np.testing.assert_allclose(np.sort(drawn["pt-drawn-1"]["x"]), np.sort(temp[0]), rtol=1e-5)
    np.testing.assert_allclose(drawn["pt-drawn-2"]["y"], [each for each in depths], rtol=1e-6)


def test_nemo_at_its_own_depths(app, tmp_path):
    """Each run's levels are at the middles of its own cells, whose thickness moves."""
    folders = []
    for name, place in (("a", 0.0), ("b", 1.0)):
        folder = tmp_path / name
        folder.mkdir()
        nemo_cells(str(folder / "run_1d_20000101_grid_T.nc"), {"votemper": "tzyx"}, [15, 45, 75], thickness="moves", place=place)
        folders.append(str(folder))
    _open(app, *folders)
    maps = {1: {"vars": ["votemper"]}, 2: {"vars": ["votemper"]}}
    with xr.open_dataset(os.path.join(folders[0], "run_1d_20000101_grid_T.nc"), decode_times=False) as ds:
        lon, lat = float(ds.nav_lon[4, 5]), float(ds.nav_lat[4, 5])
    # (b's longitudes are a degree more, and its columns half a degree wide)
    columns = []
    for folder, x in zip(folders, (5, 3)):
        with xr.open_dataset(os.path.join(folder, "run_1d_20000101_grid_T.nc"), decode_times=False) as ds:
            assert float(ds.nav_lon[4, x]) == lon
            columns.append((ds.votemper[1, :, 4, x].values, ds.e3t[1, :, 4, x].values))
    now = {number: {**one, "step": 1} for number, one in maps.items()}
    found = click(app, now, lon=lon, lat=lat)
    assert found["found"], found
    drawn, _ = plot(app, "profile", found, now)
    assert found["cell"] == {"1": {"y": 4, "x": 5}, "2": {"y": 4, "x": 3}}
    for key, (values, thickness) in zip("12", columns):
        wet = np.isfinite(values)
        np.testing.assert_allclose(drawn[f"pt-drawn-{key}"]["x"], values[wet], rtol=1e-5)
        np.testing.assert_allclose(drawn[f"pt-drawn-{key}"]["y"], (np.cumsum(thickness) - thickness / 2)[wet], rtol=1e-3)


def test_close_stops_the_reading_of_all(app, two):
    now = {1: {"step": 12}, 2: {"step": 0}}
    plot(app, "section", click(app, now), now)
    assert post(app, "/api/viewer/linked/point/close", {"page": "p"})[1] == {"ok": True}
    assert not any(slot.points._jobs for slot in app.viewers.values())


# ---- which level goes with which, and which years ----

def about(depths, positive="down", units="m"):
    return {"levels": len(depths), "level_values": list(depths), "level_positive": positive, "level_units": units, "level_labels": None, "surface_level": 0}


@pytest.mark.parametrize("ours, theirs, level, expected", [
    ((5, 50, 500), (1, 40, 60, 450), 0, 0),
    ((5, 50, 500), (1, 40, 60, 450), 2, 3),
    # one that is within its lowest cell is still in it; deeper than that is not
    ((5, 50, 500), (1, 40), 2, None),
    ((5, 50, 500), (1, 41, 60), 1, 1),
])
def test_the_nearest_depth(ours, theirs, level, expected):
    from oceanval.viewer_linked_point import matched

    one, two = about(ours), about(theirs)
    assert matched((one, list(range(len(ours)))), (two, list(range(len(theirs)))), level)[0] == expected


def test_levels_with_no_depths_go_by_their_number():
    from oceanval.viewer_linked_point import matched

    plain = dict(about((1, 2, 3)), level_positive=None)
    assert matched((plain, [0, 1, 2]), (dict(plain), [0, 1, 2]), 1) == (1, False)
    level, said = matched((about((5, 50, 500)), [0, 1, 2]), (plain, [0, 1, 2]), 1)
    assert level is None and said == "has other levels, with no depths to match them by"


# ---- names there is no room for ----

@pytest.mark.parametrize("names, most, expected", [
    (["nemo", "nemo2"], 40, ["nemo", "nemo2"]),
    # what tells none of them apart goes first, in whole words
    (["tos_Omon_ACCESS-ESM1-5_historical_gn", "tos_Omon_CESM2_historical_gn"], 20, ["…ACCESS-ESM1-5…", "…CESM2…"]),
    (["USA-VIMS-ChesROMS_ECB", "USA-VIMS-ChesROMS_ECB_forecast"], 20, ["…ECB", "…ECB_forecast"]),
    # with nothing in common, or one the start of the other, their middles go
    (["Norway-NCC-NorESM1-F-piControl", "UK-PML"], 20, ["Norway-NCC-N…Control", "UK-PML"]),
    (["a" * 50], 20, ["a" * 12 + "…" + "a" * 7]),
    # two that would then be the same are left as they are
    (["a" * 20 + "x" + "a" * 20, "a" * 20 + "y" + "a" * 20], 10, None),
])
def test_long_names(names, most, expected):
    from oceanval.viewer_point_together import fitted

    got = fitted(names, most)
    assert len(set(got)) == len(set(names))
    assert got == (expected or names)


def test_a_single_time_is_not_on_the_edge(app, tmp_path):
    """One time of a run, long before another's, is drawn whole."""
    _open(app, run(tmp_path / "a", months=1), run(tmp_path / "b", months=24, first=48))
    now = {1: {}, 2: {"absent": True}}
    drawn, reply = plot(app, "series", click(app, now), now)
    ranges = _ranges(reply["item"])["pt-x"]
    times = np.r_[drawn["pt-dots-1"]["x"], drawn["pt-drawn-2"]["x"]]
    room = 0.01 * (times.max() - times.min())
    assert ranges["start"] < times.min() - room and ranges["end"] > times.max() + room


@pytest.mark.parametrize("later, own", [(24, False), (1200, True)])
def test_runs_far_apart_have_their_own_time_axes(app, tmp_path, later, own):
    """The heatmaps of two runs of two years: one after the other they share an axis, and a century apart, which would be
    nearly all empty, each has its own."""
    a, b = run(tmp_path / "a"), run(tmp_path / "b", first=later, offset=1)
    _open(app, a, b)
    now = {1: {}, 2: {"absent": True}}
    found = click(app, now)
    for kind in ("monthyear", "section"):
        drawn, reply = plot(app, kind, found, now)
        ranges = {name: (one["start"], one["end"]) for name, one in _ranges(reply["item"]).items() if name.startswith("pt-x")}
        assert set(ranges) == ({"pt-x-1", "pt-x-2"} if own else {"pt-x"}) and set(ranges) <= set(reply["parts"])
        if kind == "monthyear":
            years = {"pt-x-1": (1999.5, 2001.5), "pt-x-2": (2099.5, 2101.5)} if own else {"pt-x": (1999.5, 2003.5)}
            assert ranges == years


# ---- a small plot for each ----

def _plots(item):
    """The panels of a figure, in order: {its name: {"title", "x" and "y" (the ids of its axes' ranges), "log" (of its axis of
    values), "lines" (the names of the data in it)}}."""
    found, nodes = {}, {}

    def index(node):
        if isinstance(node, dict):
            if "id" in node and "attributes" in node:
                nodes[node["id"]] = node
            for value in node.values():
                index(value)
        elif isinstance(node, list):
            for value in node:
                index(value)

    def whole(node):
        return nodes.get(node["id"], node) if isinstance(node, dict) and "id" in node else node

    index(item)
    for node in nodes.values():
        if node["name"] != "Figure":
            continue
        parts = node["attributes"]
        titles = [whole(one)["attributes"].get("text") for one in parts.get("above", []) if whole(one)["name"] == "Title"]
        legends = [
            [whole(each)["attributes"]["label"]["value"] for each in whole(one)["attributes"]["items"]]
            for one in parts.get("above", []) if whole(one)["name"] == "Legend"
        ]
        found[parts.get("name")] = {
            "title": titles[0] if titles else None, "legend": legends[0] if legends else None,
            "x": parts["x_range"]["id"], "y": parts["y_range"]["id"],
            "log": [whole(parts[f"{axis}_scale"])["name"] == "LogScale" for axis in "xy"],
            "data": sorted({
                name for one in parts["renderers"]
                if (name := whole(whole(one)["attributes"]["data_source"])["attributes"].get("name")) and name.startswith("pt-drawn")
            }),
            "labels": [whole(one)["attributes"].get("axis_label") for side in ("below", "left") for one in parts[side]],
        }
    return found


@pytest.mark.parametrize("kind", ["series", "seasonal", "profile", "meanprofile"])
def test_a_small_plot_for_each_simulation(app, two, kind):
    now = {1: {"step": 20}, 2: {"step": 8}}
    found = click(app, now)
    together, _ = plot(app, kind, found, now)
    drawn, reply = plot(app, kind, found, now, panels="1")
    panels = _plots(reply["item"])
    assert list(panels) == ["panel 1", "panel 2"] and [one["title"] for one in panels.values()] == ["a", "b"]
    # one line in each, which is that of the plot of both
    for (key, other), panel in zip((("1", "2"), ("2", "1")), panels.values()):
        [name] = panel["data"]
        assert name.startswith(f"pt-drawn-{key}") and f"-{other}" not in name
        for axis in "xy":
            np.testing.assert_allclose(drawn[name][axis], together[f"pt-drawn-{key}"][axis])
        # its tooltip has its own alone
        assert {"1", "2", "v1", "v2"} & set(drawn[f"pt-line-{key}"]) == {f"v{key}" if kind == "series" else key}
    # on the same axes, so that they can be compared
    assert len({one["x"] for one in panels.values()}) == len({one["y"] for one in panels.values()}) == 1


def test_a_panel_for_each_simulation_of_several_depths(app, two):
    a, b = two
    now = {1: {"step": 12}, 2: {"step": 0}}
    drawn, reply = plot(app, "depths", click(app, now), now, depths="0,2,3", panels="1")
    panels = _plots(reply["item"])
    # each has a line for each depth, called by its own
    assert {name: one["legend"] for name, one in panels.items()} == {"panel 1": ["1 m", "40 m", "100 m"], "panel 2": ["2 m", "25 m", "90 m"]}
    assert len({one["y"] for one in panels.values()}) == 1 and reply["chosen"] == [0, 2, 3]
    for key, values, levels in (("1", cell(a), (0, 2, 3)), ("2", cell(b, kelvin=True), (0, 1, 2))):
        for level in levels:
            np.testing.assert_allclose(drawn[f"pt-drawn-{key}-{level}-{key}"]["y"], values[:, level].values, rtol=1e-4)


def test_one_simulation_there_is_one_plot(app, tmp_path):
    _open(app, run(tmp_path / "a"), run(tmp_path / "b", land=[(LON, LAT)]))
    _, reply = plot(app, "series", click(app, 2), 2, panels="1")
    assert list(_plots(reply["item"])) == [None] and "b has no data there." in reply["notes"]


@pytest.fixture
def unlike(app, tmp_path):
    """Two simulations of variables that are not the same: temperature, and another, in kelvin, of the same place."""
    a, b = run(tmp_path / "a"), run(tmp_path / "b", name="other", units="K", offset=1.5)
    _open(app, a, b)
    return a, b, {1: {"label": "a: thetao"}, 2: {"label": "b: other", "vars": ["other"], "log": "1", "cmap": "magma"}}


@pytest.mark.parametrize("kind", ["series", "seasonal", "profile", "meanprofile"])
def test_variables_that_are_not_the_same_have_a_plot_and_units_each(app, unlike, kind):
    a, b, now = unlike
    found = click(app, now, same="0")
    # each value is in its own units, and the heading has neither's
    assert [one["text"].split(" ")[1] for one in found["value"]] == ["degC", "K"] and found["units"] == ""
    # (whatever the page asks for)
    drawn, reply = plot(app, kind, found, now, difference=None, same="0")
    panels, values = _plots(reply["item"]), "x" if "profile" in kind else "y"
    assert list(panels) == ["panel 1", "panel 2"] and len({one[values] for one in panels.values()}) == 2
    assert len({one["y" if values == "x" else "x"] for one in panels.values()}) == 1
    # each with its own scale, and its units beside its name or along its axis
    assert [one["log"]["xy".index(values)] for one in panels.values()] == [False, True]
    if values == "y":
        assert [one["title"] for one in panels.values()] == ["a: thetao (degC)", "b: other (K)"]
    else:
        assert [one["title"] for one in panels.values()] == ["a: thetao", "b: other"]
        assert [one["labels"][0].split("(")[1] for one in panels.values()] == ["degC)", "K)"]
    if kind == "series":
        np.testing.assert_allclose(drawn["pt-drawn-1-1"]["y"], cell(a)[:, 0].values, rtol=1e-5)
        np.testing.assert_allclose(drawn["pt-drawn-2-2"]["y"], cell(b, name="other")[:, 0].values, rtol=1e-5)
    assert not any("converted" in note for note in reply["notes"])


def test_heatmaps_of_variables_that_are_not_the_same(app, unlike):
    a, b, now = unlike
    found = click(app, now, same="0")
    for kind in ("monthyear", "section"):
        # (limits are of one variable, so none is used)
        drawn, reply = plot(app, kind, found, now, difference=None, same="0", vmin="0", vmax="1")
        panels = _plots(reply["item"])
        assert list(panels) == ["panel 1", "panel 2"] and reply["clim"] is None
        assert [one["title"] for one in panels.values()] == ["a: thetao (degC)", "b: other (K)"]
        text = json.dumps(reply["item"])
        assert text.count('"name": "pt-colours-1"') == text.count('"name": "pt-colours-2"') == 1
        assert "LogColorMapper" in text and "LinearColorMapper" in text and "difference" not in text
    np.testing.assert_allclose(np.sort(drawn["pt-cells-2"]["value"]), np.sort(cell(b, name="other").values.ravel()), rtol=1e-5)


def test_several_depths_of_variables_that_are_not_the_same(app, unlike):
    _, _, now = unlike
    _, reply = plot(app, "depths", click(app, now, same="0"), now, difference=None, same="0", depths="0,2")
    panels = _plots(reply["item"])
    assert [one["title"] for one in panels.values()] == ["a: thetao (degC)", "b: other (K)"]
    assert [one["legend"] for one in panels.values()] == [["1 m", "40 m"]] * 2 and len({one["y"] for one in panels.values()}) == 2


def _ranges(item):
    found = {}

    def walk(node):
        if isinstance(node, dict):
            if str(node.get("name", "")).startswith("Range") and "attributes" in node:
                found[node["attributes"].get("name")] = node["attributes"]
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(item)
    return found
