"""World Ocean Database bottle data (oceanval.wod): its quality control, box,
dates and depths read from small files laid out as WOD's are (contiguous
ragged arrays), by their bytes through a stand-in server and from the file
itself, the data store's pieces of it, Expand, and its recipe. No network."""

import json
import math
import os
import pickle

import numpy as np
import pandas as pd
import pytest
import requests
import xarray as xr

from oceanval import app as app_module
from oceanval import data_store, matchall, parsers, prompts, server_trouble, store_expand, store_view, wod
from oceanval.session import session_info
from oceanval.create_recipes import POINT_RECIPE_CATALOGUE, default_selection

FILL = -1.0e10
BOX = ((-10, 10), (40, 60))
NAMES = ("Nitrate", "Oxygen", "tCO2")


def _days(date):
    """Days since 1770-01-01, as WOD's time is."""
    return float((np.datetime64(date, "D") - np.datetime64("1770-01-01", "D")).astype(int))


# the casts of the file: lon, lat, time (days since 1770) or date (YYYYMMDD),
# the depths and their flags, and the values of each variable it has, their
# flags and the cast's profile flag. Which are kept, and why, is said beside each.
CASTS = [
    # kept: every level of nitrate and oxygen
    {"lon": 2.0, "lat": 50.0, "time": _days("1990-03-15") + 0.5, "date": 19900315, "z": [0, 10, 20],
     "Nitrate": {"values": [5.0, 6.0, 7.0]}, "Oxygen": {"values": [250.0, 240.0, 230.0]}},
    # kept: oxygen, without nitrate
    {"lon": 3.0, "lat": 51.0, "time": _days("1990-04-01"), "date": 19900401, "z": [0, 5],
     "Oxygen": {"values": [260.0, 255.0]}},
    # outside the box
    {"lon": 100.0, "lat": 10.0, "time": _days("1990-05-01"), "date": 19900501, "z": [0, 50],
     "Nitrate": {"values": [1.0, 2.0]}},
    # only the last level: the first is missing, the second flagged, the third's depth flagged
    {"lon": -4.0, "lat": 45.0, "time": _days("1990-06-10"), "date": 19900610, "z": [0, 10, 20, 30],
     "zflag": [0, 0, 1, 0], "Nitrate": {"values": [FILL, 8.0, 9.0, 10.0], "flags": [0, 3, 0, 0]}},
    # none: the cast's nitrate profile is flagged
    {"lon": 0.0, "lat": 55.0, "time": _days("1990-07-01"), "date": 19900701, "z": [0, 10],
     "Nitrate": {"values": [3.0, 4.0], "profile": 7}},
    # kept: lon 355 is -5, and its date is from date, as its time is missing
    {"lon": 355.0, "lat": 52.0, "time": FILL, "date": 19900820, "z": [0, 15],
     "Nitrate": {"values": [11.0, 12.0]}},
    # none: no time and no date
    {"lon": 1.0, "lat": 53.0, "time": FILL, "date": 0, "z": [0],
     "Nitrate": {"values": [13.0]}},
    # kept: dissolved inorganic carbon, which has no profile flag
    {"lon": 2.5, "lat": 50.5, "time": _days("1990-09-09"), "date": 19900909, "z": [0, 25],
     "tCO2": {"values": [2.1, 2.2]}},
]

EXPECTED = {
    "nitrate": [
        (2.0, 50.0, 1990, 3, 15, 0.0, 5.0), (2.0, 50.0, 1990, 3, 15, 10.0, 6.0), (2.0, 50.0, 1990, 3, 15, 20.0, 7.0),
        (-4.0, 45.0, 1990, 6, 10, 30.0, 10.0),
        (-5.0, 52.0, 1990, 8, 20, 0.0, 11.0), (-5.0, 52.0, 1990, 8, 20, 15.0, 12.0),
    ],
    "oxygen": [
        (2.0, 50.0, 1990, 3, 15, 0.0, 250.0), (2.0, 50.0, 1990, 3, 15, 10.0, 240.0),
        (2.0, 50.0, 1990, 3, 15, 20.0, 230.0),
        (3.0, 51.0, 1990, 4, 1, 0.0, 260.0), (3.0, 51.0, 1990, 4, 1, 5.0, 255.0),
    ],
    "dic": [(2.5, 50.5, 1990, 9, 9, 0.0, 2.1), (2.5, 50.5, 1990, 9, 9, 25.0, 2.2)],
}


def write_year(path, casts=CASTS, compressed=False):
    """A year's file laid out as WOD's are: contiguous ragged arrays, each
    variable stored in one piece, uncompressed (unless compressed)."""
    data = {
        "lat": ("casts", np.array([c["lat"] for c in casts], "f4")),
        "lon": ("casts", np.array([c["lon"] for c in casts], "f4")),
        "time": ("casts", np.array([c["time"] for c in casts], "f8")),
        "date": ("casts", np.array([c["date"] for c in casts], "i4")),
        "z": ("z_obs", np.array([x for c in casts for x in c["z"]], "f4")),
        "z_WODflag": ("z_obs", np.array([x for c in casts for x in c.get("zflag", [0] * len(c["z"]))], "i1")),
        "z_row_size": ("casts", np.array([len(c["z"]) for c in casts], "i4")),
    }
    for name in NAMES:
        values = [x for c in casts if name in c for x in c[name]["values"]]
        flags = [x for c in casts if name in c for x in c[name].get("flags", [0] * len(c[name]["values"]))]
        data[name] = (f"{name}_obs", np.array(values, "f4"))
        data[f"{name}_WODflag"] = (f"{name}_obs", np.array(flags, "i1"))
        data[f"{name}_row_size"] = ("casts", np.array([len(c[name]["values"]) if name in c else 0 for c in casts], "i4"))
        if name != "tCO2":
            data[f"{name}_WODprofileflag"] = ("casts", np.array([c[name].get("profile", 0) if name in c else 0
                                                                 for c in casts], "i1"))
    ds = xr.Dataset(data)
    encoding = {}
    for name in ds.data_vars:
        encoding[name] = {"zlib": True} if compressed else {"contiguous": True}
        encoding[name]["_FillValue"] = FILL if name in ("time", *NAMES) else None
    ds.to_netcdf(path, engine="netcdf4", encoding=encoding)
    return str(path)


def rows(df):
    """A dataframe's rows as tuples, in order, rounded as the file's float32s are."""
    out = []
    for row in df.sort_values(["month", "day", "lon", "depth"]).itertuples(index=False):
        out.append((round(float(row.lon), 3), round(float(row.lat), 3), int(row.year), int(row.month),
                    int(row.day), round(float(row.depth), 3), round(float(row.observation), 3)))
    return out


def expected(variable):
    return sorted(EXPECTED[variable], key=lambda x: (x[3], x[4], x[0], x[5]))


@pytest.fixture(scope="module")
def year_file(tmp_path_factory):
    return write_year(tmp_path_factory.mktemp("wod") / "wod_osd_1990.nc")


@pytest.fixture(scope="module")
def compressed_file(tmp_path_factory):
    return write_year(tmp_path_factory.mktemp("wod_compressed") / "wod_osd_1990.nc", compressed=True)


class FakeResponse:
    def __init__(self, status, content=b"", headers=None):
        self.status_code, self.content, self.headers = status, content, headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            # as requests raises it, with the answer
            raise requests.HTTPError(f"{self.status_code} Server Error", response=self)

    def iter_content(self, chunk_size=1):
        for i in range(0, len(self.content), chunk_size):
            yield self.content[i:i + chunk_size]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeServer:
    """NCEI's server: the files it has, by address; whether it says it sends
    byte ranges (ranges) and whether it does (sends_ranges); every GET and
    HEAD asked of it. trouble is how many more requests of an address it
    answers 503 Service Unavailable (math.inf: every one)."""

    def __init__(self, files, ranges=True, sends_ranges=True, down=False):
        self.files, self.ranges, self.sends_ranges, self.down = files, ranges, sends_ranges, down
        self.gets = []
        self.heads = []
        self.trouble = {}

    def busy(self, address):
        """Whether the server turns this request of address away."""
        left = self.trouble.get(address, 0)
        if left > 0:
            self.trouble[address] = left - 1
            return True
        return False

    def session(self):
        return FakeSession(self)


class FakeSession:
    def __init__(self, server):
        self.server = server
        self.headers = {}

    def _data(self, address):
        path = self.server.files.get(address)
        if path is None:
            return None
        with open(path, "rb") as f:
            return f.read()

    def head(self, address, timeout=None, allow_redirects=True):
        if self.server.down:
            raise requests.ConnectionError("down")
        self.server.heads.append(address)
        if self.server.busy(address):
            return FakeResponse(503)
        data = self._data(address)
        if data is None:
            return FakeResponse(404)
        headers = {"Content-Length": str(len(data))}
        if self.server.ranges:
            headers["Accept-Ranges"] = "bytes"
        return FakeResponse(200, headers=headers)

    def get(self, address, headers=None, timeout=None, stream=False):
        if self.server.down:
            raise requests.ConnectionError("down")
        if self.server.busy(address):
            return FakeResponse(503)
        data = self._data(address)
        if data is None:
            return FakeResponse(404)
        asked = (headers or {}).get("Range")
        self.server.gets.append((address, asked))
        if asked and self.server.ranges and self.server.sends_ranges:
            start, stop = (int(x) for x in asked.split("=")[1].split("-"))
            return FakeResponse(206, data[start:stop + 1])
        return FakeResponse(200, data, {"content-length": str(len(data))})


@pytest.fixture
def ncei(monkeypatch, year_file):
    """NCEI's server with the 1990 file, by byte ranges."""
    server = FakeServer({wod.url(1990): year_file})
    monkeypatch.setattr(wod, "_session", server.session)
    monkeypatch.setattr(wod, "RETRY_WAIT", 0)
    wod.clear_kept()
    yield server
    wod.clear_kept()


@pytest.fixture
def store(tmp_path):
    """Start a run with a data store in tmp_path."""

    def use(mode="always"):
        folder = str(tmp_path / "store")
        os.makedirs(folder, exist_ok=True)
        data_store.start({"folder": folder, "root": data_store.root(folder), "use": mode})
        return data_store.root(folder)

    yield use
    data_store.start(None)


def entries(root):
    with open(os.path.join(root, data_store.INDEX)) as f:
        return json.load(f)["entries"]


class TestReading:
    def test_a_file_on_disk_gives_the_values_that_pass_quality_control(self, year_file):
        got = wod.read_local(year_file, ["nitrate", "oxygen", "dic", "phosphate"], *BOX)
        for variable in ("nitrate", "oxygen", "dic"):
            assert rows(got[variable]) == expected(variable), variable
            assert list(got[variable].columns) == wod.POINT_COLUMNS
        # a variable the file does not have has no values
        assert len(got["phosphate"]) == 0 and list(got["phosphate"].columns) == wod.POINT_COLUMNS

    def test_by_their_bytes_the_values_are_the_same(self, ncei):
        got = wod.year_rows(1990, ["nitrate", "oxygen", "dic"], *BOX)
        for variable in ("nitrate", "oxygen", "dic"):
            assert rows(got[variable]) == expected(variable), variable
        # every GET asked for a range: the file was never downloaded whole
        assert ncei.gets and all(asked is not None for _, asked in ncei.gets)

    def test_runs_read_apart_or_joined_give_the_same_values(self, ncei, year_file):
        import h5py

        with h5py.File(year_file, "r") as handle:
            index = wod.read_index(handle, ["nitrate", "oxygen"])
        apart = wod.box_rows(index, wod._ByBytes(wod.url(1990), index), ["nitrate", "oxygen"], *BOX, max_gap=0)
        gets_apart = len(ncei.gets)
        ncei.gets.clear()
        joined = wod.box_rows(index, wod._ByBytes(wod.url(1990), index), ["nitrate", "oxygen"], *BOX)
        for variable in ("nitrate", "oxygen"):
            assert rows(apart[variable]) == rows(joined[variable]) == expected(variable)
        # joined, each of the six arrays (depths, their flags, two values and two flags) is one read
        assert len(ncei.gets) == 6 < gets_apart

    def test_a_server_that_sends_no_ranges_has_the_file_downloaded_whole(self, ncei):
        ncei.ranges = False
        got = wod.year_rows(1990, ["nitrate"], *BOX)
        assert rows(got["nitrate"]) == expected("nitrate")
        assert [asked for _, asked in ncei.gets] == [None]

    def test_a_server_that_says_it_sends_ranges_but_does_not_has_the_file_downloaded_whole(self, ncei):
        ncei.sends_ranges = False
        got = wod.year_rows(1990, ["nitrate"], *BOX)
        assert rows(got["nitrate"]) == expected("nitrate")
        assert ncei.gets[-1][1] is None

    def test_a_file_whose_variables_are_compressed_is_downloaded_whole(self, ncei, compressed_file):
        ncei.files[wod.url(1990)] = compressed_file
        got = wod.year_rows(1990, ["nitrate", "dic"], *BOX)
        assert rows(got["nitrate"]) == expected("nitrate")
        assert rows(got["dic"]) == expected("dic")
        assert ncei.gets[-1][1] is None

    def test_a_year_without_a_file_has_no_values(self, ncei):
        got = wod.year_rows(1991, ["nitrate"], *BOX)
        assert len(got["nitrate"]) == 0
        # a 404 is the same the next time, so it is not asked again
        assert ncei.heads == [wod.url(1991)]

    def test_a_busy_server_is_asked_again(self, ncei):
        # the HEAD, then the first block of the index, turned away
        ncei.trouble[wod.url(1990)] = 2
        got = wod.year_rows(1990, ["nitrate"], *BOX)
        assert rows(got["nitrate"]) == expected("nitrate")
        assert ncei.trouble[wod.url(1990)] == 0

    def test_a_server_still_busy_after_every_attempt_raises_its_answer(self, ncei):
        ncei.trouble[wod.url(1990)] = math.inf
        with pytest.raises(requests.HTTPError) as raised:
            wod.year_rows(1990, ["nitrate"], *BOX)
        assert server_trouble.answer_of(raised.value) == {"status": 503, "reason": "Service Unavailable"}
        assert ncei.heads == [wod.url(1990)] * wod.ATTEMPTS

    def test_a_server_that_does_not_answer_raises_its_own_error(self, ncei):
        ncei.down = True
        with pytest.raises(requests.ConnectionError):
            wod.year_rows(1990, ["nitrate"], *BOX)

    def test_runs_are_joined_across_small_gaps(self):
        first, counts = np.array([0, 3, 10, 30, 31]), np.array([3, 2, 0, 1, 4])
        assert wod.merge_runs(first, counts, 0) == [(0, 5), (30, 35)]
        assert wod.merge_runs(first, counts, 25) == [(0, 35)]

    def test_a_cast_without_a_time_takes_its_date(self):
        days = wod._cast_days(np.array([_days("2000-01-02") + 0.9, FILL, FILL]), np.array([0, 20010203, 0]), FILL)
        assert [str(x) for x in days] == ["2000-01-02", "2001-02-03", "NaT"]


NITRATE = {"kind": "wod", "variable": "nitrate"}
OXYGEN = {"kind": "wod", "variable": "oxygen"}
SAID_503 = "NOAA's server (www.ncei.noaa.gov) answered HTTP 503 Service Unavailable"


@pytest.fixture
def end_messages(monkeypatch):
    """The run's end messages, empty to start with."""
    messages = []
    monkeypatch.setitem(session_info, "end_messages", messages)
    return messages


def answering(*answers):
    """An answerer for prompts.answered_by giving answers in turn, and the
    questions asked of it, as (question, choices, details)."""
    asked = []
    left = iter(answers)

    def answerer(question, choices, details):
        asked.append((question, choices, details))
        return next(left)

    return answerer, asked


class TestYearsNotRead:
    """A year the server will not send does not stop the matchup: the user is
    told which years were read, and tries the rest again or goes on without them."""

    def test_the_user_is_told_the_years_read_and_tries_again_then_goes_on(self, ncei, end_messages):
        ncei.trouble[wod.url(1991)] = math.inf
        answerer, asked = answering("y", "n")
        gets_of_1990 = []
        with prompts.answered_by(lambda *args: gets_of_1990.append(
                len([x for x in ncei.gets if x[0] == wod.url(1990)])) or answerer(*args)):
            df = wod.download_point_data(NITRATE, 1990, 1991, *BOX, ask=True)

        assert len(asked) == 2
        question, choices, details = asked[0]
        assert question.splitlines() == [
            "WOD nitrate: 1 of 2 years read (1990).",
            f"Not read: 1991. {SAID_503}: a problem at its end, not with your simulation.",
            "Try 1991 again? (y/n) ",
        ]
        assert choices == ("y", "n")
        assert details == {"kind": "wod_years", "labels": {"y": "Try again", "n": "Continue without 1991"}}
        # tried again, 1991 alone was asked for: 1990 was kept
        assert asked[1] == asked[0] and gets_of_1990[0] == gets_of_1990[1] > 0
        assert ncei.heads.count(wod.url(1991)) == 2 * wod.ATTEMPTS

        assert rows(df) == expected("nitrate") and df.attrs["missing_years"] == [1991]
        assert end_messages == [
            f"WOD nitrate was matched up without 1991: {SAID_503}. The next matchup run tries it again."
        ]

    def test_tried_again_once_the_server_is_back_nothing_is_missing(self, ncei, end_messages):
        # busy for the whole of the first try
        ncei.trouble[wod.url(1991)] = wod.ATTEMPTS
        answerer, asked = answering("y")
        with prompts.answered_by(answerer):
            df = wod.download_point_data(NITRATE, 1990, 1991, *BOX, ask=True)
        assert len(asked) == 1
        assert rows(df) == expected("nitrate") and df.attrs["missing_years"] == []
        assert end_messages == []

    @pytest.mark.parametrize("ask, anyone", [(False, True), (True, False)], ids=["ask_false", "no_one_to_ask"])
    def test_with_no_one_to_ask_it_goes_on_without_them(self, ncei, end_messages, monkeypatch, capsys, ask, anyone):
        ncei.trouble[wod.url(1991)] = math.inf
        monkeypatch.setattr(prompts, "interactive", lambda: anyone)
        answerer, asked = answering()
        with prompts.answered_by(answerer):
            df = wod.download_point_data(NITRATE, 1990, 1991, *BOX, ask=ask)
        assert asked == []
        assert rows(df) == expected("nitrate") and df.attrs["missing_years"] == [1991]
        said = capsys.readouterr().out
        assert "WOD NITRATE IS WITHOUT 1991" in said and f"Not read: 1991. {SAID_503}." in said
        assert len(end_messages) == 1

    def test_a_year_gone_without_is_asked_for_again_but_not_asked_about(self, ncei, end_messages):
        ncei.trouble[wod.url(1991)] = math.inf
        answerer, asked = answering("n", "n")
        with prompts.answered_by(answerer):
            wod.download_point_data(NITRATE, 1990, 1991, *BOX, ask=True)
            heads = ncei.heads.count(wod.url(1991))
            # the same year again, for another variable: asked for, but not asked about
            df = wod.download_point_data(OXYGEN, 1990, 1991, *BOX, ask=True)
            assert ncei.heads.count(wod.url(1991)) == 2 * heads
            assert len(asked) == 1 and df.attrs["missing_years"] == [1991]
            assert rows(df) == expected("oxygen")
            # another year is asked about, with those gone without
            ncei.trouble[wod.url(1992)] = math.inf
            df = wod.download_point_data(OXYGEN, 1990, 1992, *BOX, ask=True)
        assert len(asked) == 2 and df.attrs["missing_years"] == [1991, 1992]
        assert asked[1][0].splitlines()[1:] == [
            f"Not read: 1991-1992. {SAID_503}: a problem at its end, not with your simulation.",
            "Try these 2 years again? (y/n) ",
        ]
        assert asked[1][2]["labels"]["n"] == "Continue without them"
        assert len(end_messages) == 3

    def test_no_year_read_is_said_so(self, ncei, end_messages):
        ncei.trouble[wod.url(1990)] = math.inf
        answerer, asked = answering("n")
        with prompts.answered_by(answerer):
            df = wod.download_point_data(NITRATE, 1990, 1990, *BOX, ask=True)
        assert asked[0][0].splitlines()[0] == "WOD nitrate: no year could be read."
        assert len(df) == 0 and df.attrs["missing_years"] == [1990]

    def test_once_years_in_a_row_cannot_be_read_the_rest_are_not_asked_for(self, ncei):
        for year in range(1991, 1996):
            ncei.trouble[wod.url(year)] = math.inf
        box = (*BOX[0], *BOX[1])
        [got] = wod.download_years([("nitrate", 1990, 1995, box)])
        assert rows(got[1990]) == expected("nitrate")
        assert all(isinstance(got[x], requests.HTTPError) for x in range(1991, 1996))
        asked = sorted(set(ncei.heads) - {wod.url(1990)})
        assert asked == [wod.url(x) for x in range(1991, 1991 + wod.GIVE_UP_AFTER)]

    def test_with_a_store_the_years_read_are_kept_beside_one_that_was_not(self, ncei, store, end_messages):
        root = store()
        ncei.trouble[wod.url(1991)] = math.inf
        df = wod.download_point_data(NITRATE, 1990, 1991, *BOX)
        assert rows(df) == expected("nitrate") and df.attrs["missing_years"] == [1991]
        assert [(x["variable"], x["year"]) for x in entries(root)] == [("nitrate", 1990)]

        # once the server is back, 1991 alone is asked for
        ncei.trouble.clear()
        ncei.gets.clear()
        df = wod.download_point_data(NITRATE, 1990, 1991, *BOX)
        assert rows(df) == expected("nitrate") and df.attrs["missing_years"] == []
        assert sorted((x["variable"], x["year"]) for x in entries(root)) == [("nitrate", 1990), ("nitrate", 1991)]
        assert not any(address == wod.url(1990) for address, _ in ncei.gets)

    def test_a_year_not_read_is_taken_from_the_store_if_it_has_it(self, ncei, store, end_messages):
        store("fallback")
        wod.download_point_data(NITRATE, 1990, 1991, *BOX)
        # a new run, which asks the server again for what the store has, and is turned away for 1990
        store("fallback")
        ncei.trouble[wod.url(1990)] = math.inf
        answerer, asked = answering()
        with prompts.answered_by(answerer):
            df = wod.download_point_data(NITRATE, 1990, 1991, *BOX, ask=True)
        assert asked == [] and df.attrs["missing_years"] == []
        assert rows(df) == expected("nitrate")
        assert len(end_messages) == 1 and "the copy in your data store" in end_messages[0]

    def test_filling_the_store_counts_the_years_not_read(self, ncei, store):
        root = store()
        ncei.trouble[wod.url(1991)] = math.inf
        failed, told = {}, []
        counts = data_store.wod(["oxygen"], 1990, 1991, *BOX, wod.download_years, store_only=True,
                                on_piece=lambda what, status: told.append((what, status)), failed=failed)
        assert counts["oxygen"]["saved"] == 1 and counts["oxygen"]["failed"] == 1
        assert list(failed) == [("oxygen", 1991)] and told == [(("oxygen", 1990), "saved"), (("oxygen", 1991), "failed")]
        assert [(x["variable"], x["year"]) for x in entries(root)] == [("oxygen", 1990)]

    def test_without_failed_a_year_not_read_raises(self, ncei, store):
        store()
        ncei.trouble[wod.url(1991)] = math.inf
        with pytest.raises(requests.HTTPError):
            data_store.wod(["oxygen"], 1990, 1991, *BOX, wod.download_years)

    def test_the_report_says_which_years_are_missing(self):
        assert wod.report_text(None) is None
        assert wod.report_text({"start": 1990}) is None
        assert wod.report_text({"missing_years": []}) is None
        assert wod.report_text({"missing_years": [1979]}) == (
            "The World Ocean Database's file for 1979 could not be downloaded when this matchup was made, "
            "so that year is not compared."
        )
        assert wod.report_text({"missing_years": [1979, 1980, 1983]}) == (
            "The World Ocean Database's files for 1979-1980, 1983 could not be downloaded when this matchup "
            "was made, so those years are not compared."
        )


class TestInAMatchup:
    """A WOD matchup made without some years records them, its report page says
    so, and the next run makes it again. The observations are a stand-in."""

    @pytest.fixture(scope="class")
    @classmethod
    def runs(cls, tmp_path_factory):
        import oceanval

        obs = pd.read_csv("data/evaldata/point/nws/all/temperature/model_temperature.csv")
        obs = obs.query("month == 1").iloc[::500].loc[:, wod.POINT_COLUMNS].reset_index(drop=True)
        out_dir = tmp_path_factory.mktemp("wod_matchup")
        calls, records = [], []

        def download(recipe, start, end, lon_lim, lat_lim, **more):
            calls.append(more)
            df = obs.copy()
            # the first run goes without a year
            df.attrs["missing_years"] = [2000] if len(calls) == 1 else []
            return df

        patch = pytest.MonkeyPatch()
        patch.setattr(wod, "download_point_data", download)
        try:
            # the third run has nothing to make again
            for _ in range(3):
                oceanval.reset()
                oceanval.add_point_comparison(
                    name="nitrate", model_variable="N3_n", recipe={"nitrate": "wod"},
                    vertical=True, start=2000, end=2000,
                )
                matchall.matchup(
                    sim_dir="data/example", start=2000, end=2000, ask=False,
                    thickness="data/example/e3t.nc", cores=1, out_dir=str(out_dir),
                )
                [record] = glob_records(out_dir)
                with open(record, "rb") as f:
                    records.append(pickle.load(f))
        finally:
            patch.undo()
            oceanval.reset()
        return calls, records

    def test_it_is_told_whether_to_ask(self, runs):
        calls, _ = runs
        assert calls[0] == {"ask": False}

    def test_the_years_gone_without_are_recorded_and_said_on_its_page(self, runs):
        _, records = runs
        assert records[0]["missing_years"] == [2000]
        assert "2000 could not be downloaded" in wod.report_text(records[0])

    def test_the_next_run_makes_it_again(self, runs):
        calls, records = runs
        # made again by the second run alone: the third kept what the second made
        assert len(calls) == 2
        assert records[1]["missing_years"] == records[2]["missing_years"] == []
        assert wod.report_text(records[1]) is None

    def test_one_with_none_missing_is_kept(self, tmp_path):
        out = str(tmp_path / "wod_all_nitrate.csv")
        comparison = {"recipe": {"kind": "wod", "variable": "nitrate"}}
        assert matchall._wod_missing_years(out, comparison) == []
        for missing, said in [([1979, 1983], [1979, 1983]), ([], [])]:
            with open(tmp_path / "matchup_dict.pkl", "wb") as f:
                pickle.dump({"start": 1979, "missing_years": missing}, f)
            assert matchall._wod_missing_years(out, comparison) == said
        # another source's record never says so
        assert matchall._wod_missing_years(out, {"recipe": {"kind": "ices"}}) == []


def glob_records(out_dir):
    """The matchup records of the point matchups in out_dir."""
    import glob

    return glob.glob(os.path.join(str(out_dir), "oceanval_matchups", "point", "*", "*", "*", "matchup_dict.pkl"))


class TestDownload:
    def test_without_a_store_a_variables_years_are_read_once(self, ncei):
        first = wod.download_point_data({"kind": "wod", "variable": "nitrate"}, 1990, 1991, *BOX)
        assert rows(first) == expected("nitrate")
        gets = len(ncei.gets)
        again = wod.download_point_data({"kind": "wod", "variable": "nitrate"}, 1990, 1990, *BOX)
        assert rows(again) == expected("nitrate") and len(ncei.gets) == gets

    def test_years_before_1900_are_left_out(self, ncei, monkeypatch):
        asked = []
        monkeypatch.setattr(wod, "year_rows", lambda year, *args: asked.append(year) or {"nitrate": pd.DataFrame(columns=wod.POINT_COLUMNS)})
        wod.download_point_data({"kind": "wod", "variable": "nitrate"}, 1890, 1901, *BOX)
        assert asked == [1900, 1901]

    def test_the_store_keeps_a_piece_for_each_variable_and_year(self, ncei, store):
        root = store()
        df = wod.download_point_data({"kind": "wod", "variable": "nitrate"}, 1990, 1991, *BOX)
        assert rows(df) == expected("nitrate")
        kept = sorted((x["kind"], x["variable"], x["year"], x["rows"], tuple(x["box"])) for x in entries(root))
        assert kept == [("wod", "nitrate", 1990, 6, (-10, 10, 40, 60)), ("wod", "nitrate", 1991, 0, (-10, 10, 40, 60))]
        assert all(x["url"] == wod.url(x["year"]) and x["dataset"] == "wod" for x in entries(root))

        # what is held is used without the server, and a smaller box is cut from it
        ncei.down = True
        smaller = wod.download_point_data({"kind": "wod", "variable": "nitrate"}, 1990, 1991, (-5, 5), (44, 60))
        assert rows(smaller) == [x for x in expected("nitrate") if -5 <= x[0] <= 5 and 44 <= x[1] <= 60]
        # the store's own check finds nothing wrong with the pieces
        assert data_store.check(root)["problems"] == 0

    def test_variables_asked_for_together_read_each_year_once(self, ncei, store, monkeypatch):
        store()
        asked = []
        read = wod.year_rows

        def counted(year, variables, lon_lim, lat_lim):
            asked.append((year, tuple(variables)))
            return read(year, variables, lon_lim, lat_lim)

        monkeypatch.setattr(wod, "year_rows", counted)
        got = data_store.wod(["nitrate", "oxygen"], 1990, 1990, *BOX, wod.download_years)
        assert asked == [(1990, ("nitrate", "oxygen"))]
        assert rows(pd.concat(got["oxygen"])) == expected("oxygen")


class TestStoreViewAndExpand:
    @pytest.fixture
    def folder(self, tmp_path, oceanvalrc):
        path = tmp_path / "expand_store"
        path.mkdir()
        oceanvalrc.write_text(json.dumps({"settings": {"data_store": str(path)}}))
        yield path
        data_store.start(None)

    def test_expand_keeps_each_variable_and_year_and_the_page_shows_them(self, folder, ncei):
        news = []
        done = store_expand.run(
            [{"name": "nitrate", "recipe": "wod"}, {"name": "oxygen", "recipe": "wod"}], [1990, 1991],
            [-10, 10], [40, 60], None, progress=news.append,
        )
        assert done
        root = data_store.root(str(folder))
        assert sorted((x["variable"], x["year"]) for x in entries(root)) == [
            ("nitrate", 1990), ("nitrate", 1991), ("oxygen", 1990), ("oxygen", 1991)]
        last = [x for x in news if x.get("item") == "wod"][-1]
        assert (last["status"], last["done"], last["total"]) == ("done", 4, 4)

        held, problem = data_store.pieces(root)
        assert problem is None or not problem
        row = {"point": True, "recipe": "wod", "name": "nitrate", "water_column": True}
        year, column, extent, all_years, whole = store_view._stored(row, held, extent=True)
        # 1991 has no file, so no data: only 1990 is said, and new bottle data can come, so it is never complete
        assert (year, column, all_years, whole) == ("1990", "All depths", None, False)
        assert extent == "lon -5 to 2, lat 45 to 52"

    def test_expand_needs_years_and_an_area_for_wod(self):
        assert store_expand.needs_years("nitrate", "wod")
        assert store_expand.needs_area("wod")
        assert "wod" in store_view.LIVE


class TestRecipe:
    @pytest.mark.parametrize("variable", sorted(wod.VARIABLES))
    def test_each_variable_is_a_recipe(self, variable):
        found = parsers.find_recipe({variable: "wod"})
        assert found["point"] and found["wod_variable"] == variable and found["source"] == "WOD"
        assert found["builtin"] == "wod"

    def test_temperature_is_not_one(self):
        with pytest.raises(ValueError, match="wod is only for"):
            parsers.find_recipe({"temperature": "wod"})

    def test_matchups_read_it_with_this_module(self):
        assert matchall.POINT_SOURCES["wod"] is wod
        assert matchall.recipe_years({"kind": "wod", "variable": "nitrate"}, "nitrate", 2000, 2001)[0] == 1900

    def test_the_catalogue_has_each_variable_with_the_files_units(self):
        entries = {x["variable"]: x for x in POINT_RECIPE_CATALOGUE if x["recipe"] == "wod"}
        assert sorted(entries) == sorted(wod.VARIABLES)
        for variable, entry in entries.items():
            units = wod.UNITS[variable]
            shown = {"umol/kg": "µmol/kg", "umol/l": "µmol/l", "ugram/l": "µg/l", "mmol/l": "mmol/l",
                     None: "pH units"}[units]
            assert entry["units"] == shown, variable

    def test_it_is_never_ticked_by_default(self):
        mapping = {variable: variable for variable in wod.VARIABLES}
        chosen = default_selection(mapping, "global")
        assert not any(recipe == "wod" for _, recipe in chosen)

    def test_the_app_lists_it_with_a_label(self):
        rows = [x for x in app_module.BUILTIN_DATASETS if x["recipe"] == "wod"]
        assert len(rows) == len(wod.VARIABLES)
        assert all(x["dataset"] == "World Ocean Database bottle data" and x["region"] == "Global" for x in rows)
