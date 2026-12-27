"""The data of the OceanVal window's map of point matchups (oceanval.matchup_map): what there is at each location and in
each month, what is written for the page's script (read back here on its own and compared with the csv), and the rows
selected on the map.

tests/test_matchup_viewer_browser.py checks the map itself, in the window."""

import base64
import copy
import json
import os
import re

import dill
import numpy as np
import pandas as pd
import pytest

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
    """df as matchup() saves a point matchup, and what write_matchup takes of it."""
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
