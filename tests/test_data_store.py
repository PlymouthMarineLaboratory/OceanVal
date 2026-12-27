"""The data store: built-in observational data kept for later matchups.

The servers are stood in for by local files: nctoolkit's open_thredds is
replaced by one opening the file a url stands for, as the network is not to
be relied on here.
"""

import json
import os
import pathlib
import re
import shutil
import tempfile
import threading
import time
import urllib.parse

import nctoolkit as nc
import numpy as np
import pandas as pd
import pytest
import xarray as xr

import oceanval
from oceanval import data_store, ices, user_settings
from oceanval.parsers import find_recipe
from oceanval.session import session_info

WOA_URLS = find_recipe({"nitrate": "woa23"})["obs_path"]
COBE2_URL = find_recipe({"temperature": "cobe2"})["obs_path"]
COBE2_DOWNLOAD = data_store.DOWNLOADS["cobe2"][COBE2_URL]
# the example model's area, about 3.1-3.4E, 54.0-54.5N
MODEL_BOX = (3.11, 3.44, 54.0, 54.47)


def boom(*args, **kwargs):
    raise ConnectionError("Connection timed out: www.ncei.noaa.gov")


def _write(path, data, lon, lat, times, depth=None, name="n_an"):
    dims = ("time",) + (("depth",) if depth is not None else ()) + ("lat", "lon")
    coords = {"time": times, "lat": lat, "lon": lon}
    if depth is not None:
        coords["depth"] = depth
    ds = xr.Dataset({name: (dims, data.astype("float32"))}, coords=coords)
    ds.lon.attrs = {"units": "degrees_east", "standard_name": "longitude"}
    ds.lat.attrs = {"units": "degrees_north", "standard_name": "latitude"}
    if depth is not None:
        ds.depth.attrs = {"units": "m", "positive": "down", "axis": "Z"}
    ds.to_netcdf(path)


@pytest.fixture(scope="module")
def woa_files(tmp_path_factory):
    """A WOA23-like nitrate file per month: 0.1 degree, five levels, over
    more of the North Sea than the example model has."""
    folder = tmp_path_factory.mktemp("woa")
    rng = np.random.default_rng(1)
    lon = np.round(np.arange(-4.95, 12, 0.1), 2)
    lat = np.round(np.arange(48.05, 62, 0.1), 2)
    files = {}
    for month in range(1, 13):
        data = rng.random((1, 5, len(lat), len(lon))) * 10 + month
        path = folder / f"n{month:02d}.nc"
        _write(path, data, lon, lat, [np.datetime64(f"2000-{month:02d}-15")], depth=np.array([0.0, 5, 10, 20, 30]))
        files[month] = str(path)
    return files


@pytest.fixture(scope="module")
def cobe_file(tmp_path_factory):
    """A COBE2-like file: 1 degree, global, 0 to 360, latitudes falling,
    monthly from 2000 to the middle of 2002."""
    path = tmp_path_factory.mktemp("cobe") / "sst.mon.mean.nc"
    lon = np.arange(0.5, 360, 1.0)
    lat = np.arange(89.5, -90, -1.0)
    times = pd.date_range("2000-01-01", "2002-06-01", freq="MS").values
    data = np.random.default_rng(2).random((len(times), len(lat), len(lon))) * 20
    _write(path, data, lon, lat, times, name="sst")
    return str(path)


@pytest.fixture(scope="module")
def fine_cobe_file(tmp_path_factory):
    """Like cobe_file, but around the example model, in cells smaller than it is."""
    path = tmp_path_factory.mktemp("fine_cobe") / "sst.mon.mean.nc"
    lon = np.arange(0.025, 10, 0.05)
    lat = np.arange(59.975, 50, -0.05)
    times = pd.date_range("2000-01-01", "2002-06-01", freq="MS").values
    data = np.random.default_rng(3).random((len(times), len(lat), len(lon))) * 20
    _write(path, data, lon, lat, times, name="sst")
    return str(path)


class FakeServer:
    """nctoolkit's open_thredds, opening the local file a url stands for, and
    counting the urls opened."""

    def __init__(self, woa_files=None, cobe_file=None):
        self.woa_files = woa_files or {}
        self.cobe_file = cobe_file
        self.opened = []
        self.down = False
        # whether the server turns requests away (HTTP 429), and what was downloaded in its place
        self.limited = False
        self.downloaded = []
        self.download_down = False

    def local(self, url):
        found = re.search(r"_n(\d\d)_01\.nc$", url)
        if found:
            return self.woa_files[int(found.group(1))]
        if url == COBE2_URL:
            return self.cobe_file
        raise ValueError(f"no stand-in for {url}")

    def open_thredds(self, x, checks=False):
        urls = [x] if isinstance(x, str) else list(x)
        # matchup opens its first file again, by its path
        if all(os.path.exists(u) for u in urls):
            return nc.open_data(urls, checks=False)
        self.opened += urls
        if self.down:
            raise ConnectionError("Connection timed out")
        return nc.open_data([self.local(u) for u in urls], checks=False)


    def open_url(self, x, **kwargs):
        self.downloaded.append(x)
        if self.download_down or x != COBE2_DOWNLOAD:
            raise ConnectionError("Connection timed out")
        return nc.open_data(self.cobe_file, checks=False)


@pytest.fixture
def server(monkeypatch, woa_files, cobe_file):
    fake = FakeServer(woa_files, cobe_file)
    monkeypatch.setattr(nc, "open_thredds", fake.open_thredds)
    monkeypatch.setattr(nc, "open_url", fake.open_url)
    # no test asks a real server
    monkeypatch.setattr(data_store, "_server_limits", lambda url: fake.limited)
    return fake


@pytest.fixture
def store(tmp_path):
    """Start a run with a data store in tmp_path, used as asked."""
    started = []

    def use(mode="always", folder=None):
        folder = str(folder or tmp_path)
        data_store.start({"folder": folder, "root": data_store.root(folder), "use": mode})
        started.append(folder)
        return data_store.root(folder)

    yield use
    data_store.start(None)


def entries(root):
    with open(os.path.join(root, data_store.INDEX)) as handle:
        return json.load(handle)["entries"]


def retired(root):
    with open(os.path.join(root, data_store.INDEX)) as handle:
        return json.load(handle)["retired"]


def only_the_marker(root):
    """Whether the store holds nothing but the marker saying it is OceanVal's."""
    return [x.name for x in root.iterdir()] == [data_store.MARKER]


def woa_comparison():
    return {"builtin": "woa23", "obs_variable": "n_an", "recipe": True}


def values(ds):
    ds = ds.copy()
    ds.run()
    with xr.open_dataset(ds[0]) as opened:
        return opened.load()


# --------------------------------------------------------------------------
# boxes


class TestBoxes:
    def test_a_box_is_rounded_out_to_whole_degrees(self):
        assert data_store.snap([-12.34, 9.1], [48.2, 61.7]) == [-13, 10, 48, 62]
        assert data_store.snap([3, 4], [54, 55]) == [3, 4, 54, 55]

    def test_a_box_outside_the_globe_is_not_kept(self):
        assert data_store.snap([-200, 0], [0, 10]) is None
        assert data_store.snap([0, 360], [0, 10]) is None
        assert data_store.snap([10, 0], [0, 10]) is None
        assert data_store.snap(None, None) is None

    def test_a_rounding_error_past_the_globes_edge_is_the_edge(self):
        # float32 gives a grid's last latitude as 90.000008, and its longitude 180.0004
        assert data_store.snap([-180, 180.0004], [-77.01, 90.000008]) == data_store.GLOBAL
        assert data_store.snap([-180.0004, 10], [-90.000008, 20]) == [-180, 10, -90, 20]
        # an error as large as a degree is not
        assert data_store.snap([-180, 181], [0, 10]) is None
        assert data_store.snap([0, 10], [0, 91]) is None

    def test_a_box_with_most_of_the_globe_is_the_whole_globe(self):
        # a global model that stops short of Antarctica's coast
        assert data_store.snap([-180, 180], [-77.01, 89.9]) == data_store.GLOBAL
        assert data_store.snap([-179.5, 179.5], [-80, 85]) == data_store.GLOBAL

    def test_a_box_with_less_than_ninety_percent_of_the_globe_is_kept_as_it_is(self):
        # 60S to 60N is 87% of the globe's area
        assert data_store.snap([-180, 180], [-60, 60]) == [-180, 180, -60, 60]
        assert data_store.area_fraction([-180, 180, -60, 60]) == pytest.approx(np.sin(np.radians(60)))

    def test_a_box_is_cut_to_the_area_a_dataset_has_data_for(self):
        # NSBC's grid is over the north-west European shelf only
        domain = data_store.DOMAINS["nsbc"]
        assert data_store.within_domain(data_store.GLOBAL, "nsbc") == domain
        assert data_store.within_domain([-20, 13, -1, 66], "nsbc") == [-15, 13, 48, 65]
        assert data_store.within_domain([-5, 5, 50, 60], "nsbc") == [-5, 5, 50, 60]
        # a model that is not over it at all is the whole domain, and datasets with no domain of their own are left as they are
        assert data_store.within_domain([100, 120, -10, 10], "nsbc") == domain
        assert data_store.within_domain(data_store.GLOBAL, "woa23") == data_store.GLOBAL

    def test_contains_and_union(self):
        assert data_store.contains([-13, 10, 48, 62], [-12.3, 9.1, 48.2, 61.7])
        assert not data_store.contains([-13, 10, 48, 62], [-14, 9, 49, 61])
        assert data_store.union([0, 1, 2, 3], [-1, 0, 1, 5]) == [-1, 1, 1, 5]

    def test_years_are_put_in_runs(self):
        assert data_store._runs([2009, 2001, 2002, 2003, 2006, 2008]) == [
            (2001, 2003), (2006, 2006), (2008, 2009)]


# --------------------------------------------------------------------------
# keeping to the store's folder


class TestKeepingToTheStore:
    def test_paths_in_the_store_are_allowed(self, tmp_path):
        root = data_store.root(tmp_path)
        assert data_store._guard(f"{root}/woa23/a.nc", root) == f"{root}/woa23/a.nc"

    @pytest.mark.parametrize(
        "path",
        [
            "{tmp}/a.nc",
            "{root}/../a.nc",
            "{root}/woa23/../../a.nc",
            "/etc/passwd",
            "{root}",
            "",
        ],
    )
    def test_paths_outside_the_store_are_refused(self, tmp_path, path):
        root = data_store.root(tmp_path)
        with pytest.raises(data_store.OutsideTheStore):
            data_store._guard(path.format(tmp=tmp_path, root=root), root)

    def test_a_folder_not_named_for_the_store_is_refused(self, tmp_path):
        with pytest.raises(data_store.OutsideTheStore):
            data_store._guard(f"{tmp_path}/x/a.nc", str(tmp_path / "x"))

    def test_a_link_out_of_the_store_is_refused(self, tmp_path):
        root = data_store.prepare(tmp_path)
        outside = tmp_path / "outside"
        outside.mkdir()
        os.symlink(outside, os.path.join(root, "woa23"))
        with pytest.raises(data_store.OutsideTheStore):
            data_store._guard(os.path.join(root, "woa23", "a.nc"), root)

    def test_the_store_is_made_only_in_a_folder_that_exists(self, tmp_path):
        with pytest.raises(ValueError, match="does not exist"):
            data_store.prepare(tmp_path / "new")
        assert not (tmp_path / "new").exists()
        assert data_store.prepare(tmp_path) == str(tmp_path / "oceanval_datastore")

    def test_a_file_named_in_the_index_outside_the_store_is_never_removed(self, tmp_path, store):
        root = store()
        mine = tmp_path / "mine.nc"
        mine.write_text("mine")
        os.makedirs(os.path.join(root, "woa23"))
        index = {"version": 1, "entries": [
            {"kind": "gridded", "dataset": "woa23", "url": "u", "variable": "n_an", "year": None,
             "levels": "all", "box": [0, 1, 0, 1], "file": "../mine.nc"},
            {"kind": "gridded", "dataset": "woa23", "url": "u", "variable": "n_an", "year": None,
             "levels": "all", "box": [0, 1, 0, 1], "file": str(mine)},
        ]}
        with open(os.path.join(root, data_store.INDEX), "w") as handle:
            json.dump(index, handle)
        # neither can be used, and a piece replacing them leaves the file alone
        assert data_store._entries(root) == []
        source = tmp_path / "new.nc"
        source.write_text("new")
        kept = data_store._save(
            root, dict(kind="gridded", dataset="woa23", url="u", variable="n_an", year=None,
                       levels="all", box=[0, 2, 0, 2]),
            lambda path: shutil.copyfile(source, path), ".nc",
            lambda old: data_store.contains([0, 2, 0, 2], old["box"]),
        )
        assert kept is not None
        assert mine.read_text() == "mine"
        assert [x["file"] for x in entries(root)] == [kept["file"]]


# --------------------------------------------------------------------------
# the index


class TestIndex:
    def test_an_index_that_cannot_be_read_is_not_written_over(self, tmp_path, store, capsys):
        root = store()
        where = os.path.join(root, data_store.INDEX)
        with open(where, "w") as handle:
            handle.write("{ not json")
        assert data_store._entries(root) == []
        kept = data_store._save(root, dict(kind="ices", dataset="ICE", year=2000, box=[0, 1, 0, 1], rows=0),
                                None, ".csv.gz", lambda old: False)
        assert kept is None
        assert open(where).read() == "{ not json"
        assert "COULD NOT ADD TO YOUR DATA STORE" in capsys.readouterr().out

    def test_an_index_from_a_newer_oceanval_is_not_used(self, tmp_path, store):
        root = store()
        with open(os.path.join(root, data_store.INDEX), "w") as handle:
            json.dump({"version": 99, "entries": []}, handle)
        assert data_store._load(root)[1] == "it is from a newer OceanVal (version 99)"

    def test_a_store_that_cannot_be_written_to_does_not_stop_the_run(self, tmp_path, store, server):
        root = store()
        os.chmod(root, 0o500)
        try:
            ds = data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top")
        finally:
            os.chmod(root, 0o700)
        assert len(ds) == 12
        assert len(values(ds).n_an.lat) > 0

    def test_a_store_that_has_gone_is_not_used(self, tmp_path, capsys):
        data_store.start({"folder": str(tmp_path / "gone"), "root": data_store.root(tmp_path / "gone"),
                          "use": "always"})
        try:
            assert data_store.active() is None
            assert "YOUR DATA STORE CANNOT BE USED" in capsys.readouterr().out
            assert not (tmp_path / "gone").exists()
        finally:
            data_store.start(None)


# --------------------------------------------------------------------------
# gridded data


class TestGridded:
    def test_without_a_store_nothing_is_done(self, server):
        data_store.start(None)
        assert data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top") is None
        assert server.opened == []

    def test_data_not_from_oceanvals_own_recipes_is_not_kept(self, store, server):
        store()
        for comparison in [{"builtin": None, "obs_variable": "n_an"}, {"obs_variable": "n_an"}]:
            assert data_store.gridded(comparison, WOA_URLS, True, MODEL_BOX, "top") is None
        assert server.opened == []

    def test_a_download_is_kept_cut_to_the_model_area(self, store, server):
        root = store()
        ds = data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top")
        assert len(server.opened) == 12
        kept = entries(root)
        assert len(kept) == 12
        assert {tuple(x["box"]) for x in kept} == {(3, 4, 54, 55)}
        assert {x["levels"] for x in kept} == {"top"}
        assert all(x["file"].startswith("woa23/") for x in kept)
        got = values(ds)
        assert float(got.lon.min()) >= 3 and float(got.lon.max()) <= 4
        assert len(got.depth) == 1

    def test_what_is_kept_is_used_without_the_server(self, store, server):
        store()
        first = values(data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top"))
        server.opened.clear()
        server.down = True
        store()
        second = values(data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top"))
        assert server.opened == []
        xr.testing.assert_equal(first.n_an, second.n_an)

    def test_a_smaller_area_is_taken_from_a_larger_one(self, store, server):
        store()
        data_store.gridded(woa_comparison(), WOA_URLS, True, (0.2, 8.7, 50.1, 58.9), "top")
        server.opened.clear()
        store()
        data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top")
        assert server.opened == []

    def test_all_the_levels_serve_the_top(self, store, server):
        store()
        data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "all")
        server.opened.clear()
        store()
        top = values(data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top"))
        assert server.opened == []
        # matchup takes the top level itself
        assert len(top.depth) == 5

    def test_the_top_level_does_not_serve_all_of_them(self, store, server):
        root = store()
        data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top")
        server.opened.clear()
        store()
        data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "all")
        assert len(server.opened) == 12
        # all the levels replace the top one
        assert {x["levels"] for x in entries(root)} == {"all"}
        assert len(entries(root)) == 12

    def test_a_wider_area_replaces_the_piece_with_one_covering_both(self, store, server):
        root = store()
        data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top")
        first_files = {x["file"] for x in entries(root)}
        store()
        data_store.gridded(woa_comparison(), WOA_URLS, True, (-2.5, -1.2, 55.1, 56.3), "top")
        kept = entries(root)
        assert len(kept) == 12
        assert {tuple(x["box"]) for x in kept} == {(-3, 4, 54, 57)}
        # the pieces replaced are kept a day, as another run may be reading them
        for name in first_files:
            assert os.path.exists(os.path.join(root, name))
        assert {x["file"] for x in retired(root)} == first_files
        server.opened.clear()
        store()
        data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top")
        assert server.opened == []

    def test_fallback_downloads_every_time(self, store, server):
        store("fallback")
        data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top")
        server.opened.clear()
        root = store("fallback")
        data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top")
        assert len(server.opened) == 12
        # replacing what was kept, not adding to it
        assert len(entries(root)) == 12

    def test_fallback_does_not_download_again_in_the_same_run(self, store, server):
        store("fallback")
        data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top")
        server.opened.clear()
        data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top")
        assert server.opened == []

    def test_fallback_uses_the_store_when_a_download_fails(self, store, server, capsys):
        store("fallback")
        first = values(data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top"))
        server.down = True
        session_info["end_messages"] = []
        store("fallback")
        capsys.readouterr()
        second = values(data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top"))
        xr.testing.assert_equal(first.n_an, second.n_an)
        out = capsys.readouterr().out
        assert "COULD NOT DOWNLOAD WOA23 N_AN" in out
        assert "is used instead" in out
        assert any("could not be downloaded" in x for x in session_info["end_messages"])

    @pytest.mark.parametrize("mode", ["always", "fallback"])
    def test_a_failed_download_not_in_the_store_still_fails(self, store, server, mode):
        store(mode)
        server.down = True
        with pytest.raises(ConnectionError):
            data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top")

    def test_a_year_at_a_time_and_not_one_still_being_added_to(self, store, server):
        root = store()
        comparison = {"builtin": "cobe2", "obs_variable": "sst", "recipe": True}
        ds = data_store.gridded(comparison, COBE2_URL, True, (-10.3, 5.2, 45.1, 60.2), "all",
                                years=[2000, 2001, 2002])
        assert len(ds) == 1
        got = values(ds)
        assert len(got.time) == 30
        kept = entries(root)
        # 2002 has only six months, so it is not kept
        assert sorted(x["year"] for x in kept) == [2000, 2001]
        assert {tuple(x["box"]) for x in kept} == {(-11, 6, 45, 61)}

        server.opened.clear()
        server.down = True
        store()
        again = values(data_store.gridded(comparison, COBE2_URL, True, (-10.3, 5.2, 45.1, 60.2), "all",
                                          years=[2000, 2001]))
        assert server.opened == []
        assert len(again.time) == 24
        np.testing.assert_array_equal(again.sst.values, got.sst.values[:24])


COBE2_BOX = (-10.3, 5.2, 45.1, 60.2)


def _gridded_recipes():
    """(variable, recipe) of every gridded built-in the store keeps, a file at a time."""
    from oceanval.create_recipes import RECIPE_CATALOGUE

    return sorted(
        {(e["variable"], e["recipe"]) for e in RECIPE_CATALOGUE
         if e["recipe"] in data_store.GRIDDED and e["recipe"] not in data_store.BY_YEAR}
    )


def _complete_cases(models):
    """(variable, recipe, model) for TestCompleteMeansNothingIsDownloaded: every dataset on the first model's area,
    and every area for one of each dataset read over thredds, the datasets cut to the model's area (and NSBC to its
    own domain too). A dataset that is a plain file is kept whole, whatever the model's area (see
    data_store.gridded)."""
    first, *others = list(models)
    cases = [(name, recipe, first) for name, recipe in _gridded_recipes()]
    for name, recipe in (("nitrate", "woa23"), ("nitrate", "nsbc"), ("chlorophyll", "occci")):
        assert (name, recipe) in _gridded_recipes()
        cases += [(name, recipe, model) for model in others]
    return cases


def _hold(root, dataset, url, variable, box, levels="all"):
    """Put a piece of a server's file in the store, as a download does."""
    def write(path):
        xr.Dataset(
            {variable: (("lat", "lon"), np.ones((2, 2), "float32"))},
            coords={"lat": [50.0, 51.0], "lon": [0.0, 1.0]},
        ).to_netcdf(path)

    entry = dict(kind="gridded", dataset=dataset, url=url, variable=variable, year=None, levels=levels, box=box)
    assert data_store._save(root, entry, write, ".nc", lambda old: False) is not None


class TestCompleteMeansNothingIsDownloaded:
    """A dataset the data store page calls complete is taken from the store
    whatever the model's area, for every one of OceanVal's gridded datasets."""

    MODELS = {
        "global": (-179.9965, 179.9903, -82.1, 89.74),  # eORCA1's cells
        "global, lat to 90.000008": (-180, 180, -77, 90.000008),
        "north-west European shelf": (-19.9, 13.0, 40.1, 65.0),
        "Mediterranean": (-6, 36, 30, 46),
        "North Sea, partly outside NSBC": (-20, 13, -1, 66),
    }

    @pytest.mark.parametrize("name,recipe,model", _complete_cases(MODELS))
    def test_a_complete_dataset_is_not_downloaded_again(self, store, monkeypatch, name, recipe, model):
        from oceanval import store_view
        from oceanval.create_recipes import _WOA23_PERIODS

        try:
            found = find_recipe({name: recipe})
        except ValueError:
            found = find_recipe({name: recipe}, start=_WOA23_PERIODS[-1][0], end=_WOA23_PERIODS[-1][1])
        paths = found["obs_path"]
        urls = [paths] if isinstance(paths, str) else list(paths)
        # OCCCI has a file for each of 324 months: the first few are enough
        urls = urls[:3] if recipe == "occci" else urls
        root = store()
        domain = data_store.DOMAINS.get(recipe, data_store.GLOBAL)
        # all of what the data store page counts (every decade's files, for WOA23's temperature and salinity)
        for url in (urls if recipe == "occci" else store_view._urls(name, recipe)[0]):
            _hold(root, recipe, url, found["obs_variable"], list(domain))
        if recipe != "occci":
            held, _ = data_store.pieces(root)
            assert store_view._gridded_state(name, recipe, held)[1], "the data store page does not call it complete"

        def never(*args, **kwargs):
            raise AssertionError(f"{recipe} {name} was downloaded again")

        monkeypatch.setattr(data_store, "_fetch_gridded", never)
        monkeypatch.setattr(nc, "open_thredds", never)
        comparison = {"builtin": recipe, "obs_variable": found["obs_variable"]}
        for levels in ("all", "top"):
            ds = data_store.gridded(comparison, urls if len(urls) > 1 else urls[0], bool(found["thredds"]),
                                    self.MODELS[model], levels)
            assert ds is not None

    def test_a_box_the_store_cannot_keep_is_said_not_to_be_used(self, store, capsys):
        store()
        data_store._warned.clear()
        comparison = {"builtin": "woa23", "obs_variable": "n_an"}
        assert data_store.gridded(comparison, WOA_URLS, True, (float("nan"), 10, 0, 10), "all") is None
        assert "DATA STORE IS NOT USED" in capsys.readouterr().out.upper()


class TestDownloadingInsteadOfThredds:
    """PSL's thredds server turns requests away (429) if it is asked for too many,
    as reading COBE2 over it does: the file is downloaded instead."""

    @staticmethod
    def comparison():
        return {"builtin": "cobe2", "obs_variable": "sst", "recipe": True}

    def years(self, years=(2000, 2001)):
        return data_store.gridded(self.comparison(), COBE2_URL, True, COBE2_BOX, "all", years=list(years))

    def test_the_recipe_is_read_over_thredds(self):
        recipe = find_recipe({"temperature": "cobe2"})
        assert recipe["thredds"] is True
        assert recipe["obs_path"] in data_store.DOWNLOADS["cobe2"]

    def test_a_server_that_answers_is_read_over_thredds(self, store, server):
        store()
        self.years()
        assert server.opened and server.downloaded == []

    def test_a_server_turning_requests_away_is_not_asked_and_the_file_is_downloaded(self, store, server, capsys):
        root = store()
        server.limited = True
        got = values(self.years([2000, 2001, 2002]))
        assert server.opened == []
        assert server.downloaded == [COBE2_DOWNLOAD]
        assert len(got.time) == 30
        assert "downloaded instead" in capsys.readouterr().out
        # kept under the thredds address, a year at a time and not the unfinished one
        kept = entries(root)
        assert sorted(x["year"] for x in kept) == [2000, 2001]
        assert {x["url"] for x in kept} == {COBE2_URL}
        assert {tuple(x["box"]) for x in kept} == {(-11, 6, 45, 61)}

    def test_what_was_downloaded_is_found_without_either_server(self, store, server):
        store()
        server.limited = True
        first = values(self.years())
        server.opened.clear()
        server.downloaded.clear()
        server.down = server.download_down = True
        store()
        again = values(self.years())
        assert server.opened == [] and server.downloaded == []
        np.testing.assert_array_equal(again.sst.values, first.sst.values)

    def test_a_server_that_fails_is_replaced_by_the_download(self, store, server):
        root = store()
        server.down = True
        got = values(self.years())
        assert server.opened and server.downloaded == [COBE2_DOWNLOAD]
        assert len(got.time) == 24
        assert sorted(x["year"] for x in entries(root)) == [2000, 2001]

    def test_both_failing_is_the_downloads_failure(self, store, server):
        store()
        server.down = server.download_down = True
        with pytest.raises(ConnectionError):
            self.years()

    def test_the_store_is_used_if_both_fail_in_fallback_mode(self, store, server):
        store("fallback")
        first = values(self.years())
        server.down = server.download_down = True
        store("fallback")
        with pytest.warns(UserWarning, match="COBE2|could not download"):
            again = values(self.years())
        np.testing.assert_array_equal(again.sst.values, first.sst.values)

    def test_a_file_that_is_not_the_built_in_one_is_never_swapped(self, store, server):
        store()
        server.limited = True
        other = "https://example.org/thredds/dodsC/mine/sst.mon.mean.nc"
        assert data_store.download_instead("cobe2", other) is None
        assert data_store.download_instead("woa23", COBE2_URL) is None
        assert data_store.download_instead("cobe2", COBE2_URL) == COBE2_DOWNLOAD

    def test_oisst_is_read_over_thredds_and_downloaded_in_its_place(self):
        recipe = find_recipe({"temperature": "oisst"})
        assert recipe["thredds"] is True
        assert recipe["obs_path"] in data_store.DOWNLOADS["oisst"]
        assert "oisst" in data_store.BY_YEAR and "oisst" in data_store.GRIDDED
        assert data_store._download_of("oisst", recipe["obs_path"]) == data_store.DOWNLOADS["oisst"][recipe["obs_path"]]
        assert data_store._download_of("oisst", COBE2_URL) is None

    def test_sea_ice_has_its_own_file_to_download_in_its_place(self):
        """COBE2's and OISST's sea ice are files of their own beside their SST."""
        for source in ("cobe2", "oisst"):
            sst = find_recipe({"temperature": source})["obs_path"]
            ice = find_recipe({"siconc": source})["obs_path"]
            assert ice != sst
            assert data_store._download_of(source, ice).endswith("/icec.mon.mean.nc")
            assert data_store._download_of(source, sst).endswith("/sst.mon.mean.nc")


CORALTEMP_URL = find_recipe({"temperature": "coraltemp"})["obs_path"]


class FakeErddap:
    """erddap.fetch and erddap.years: a CoralTemp-like file of the years and
    box asked for, 0.05 degree, to October 2002, and what was asked."""

    def __init__(self, folder):
        self.folder = folder
        self.asked = []
        self.down = False

    def years(self, dataset):
        if self.down:
            raise ConnectionError("Connection timed out")
        return [2000, 2001, 2002]

    def fetch(self, dataset, wanted, box):
        self.asked.append((dataset, list(wanted), list(box)))
        if self.down:
            raise ConnectionError("Connection timed out")
        lon = np.arange(box[0] + 0.025, box[1], 0.05)
        lat = np.arange(box[3] - 0.025, box[2], -0.05)
        times = [
            t + np.timedelta64(15, "D")
            for year in wanted
            for t in pd.date_range(f"{year}-01-01", periods=10 if year == 2002 else 12, freq="MS").values
        ]
        data = np.stack([np.full((len(lat), len(lon)), float(pd.Timestamp(t).year % 100)) for t in times])
        path = os.path.join(self.folder, f"answer_{len(self.asked)}.nc")
        _write(path, data, lon, lat, times, name="sea_surface_temperature")
        return nc.open_data(path, checks=False)


class TestCoralTemp:
    """CoralTemp is asked of its ERDDAP server for the model's box, a year at a
    time (oceanval.erddap), and kept a year at a time like COBE2."""

    @staticmethod
    def comparison():
        return {"builtin": "coraltemp", "obs_variable": "sea_surface_temperature", "recipe": True}

    @pytest.fixture
    def erddap_server(self, monkeypatch, tmp_path):
        fake = FakeErddap(str(tmp_path))
        monkeypatch.setattr(data_store.erddap, "fetch", fake.fetch)
        monkeypatch.setattr(data_store.erddap, "years", fake.years)
        # nothing of it is read over thredds or downloaded
        monkeypatch.setattr(nc, "open_thredds", boom)
        monkeypatch.setattr(nc, "open_url", boom)
        return fake

    def years(self, years):
        return data_store.gridded(self.comparison(), CORALTEMP_URL, False, MODEL_BOX, "all", years=list(years))

    def test_the_years_are_asked_for_in_the_box_and_kept(self, store, erddap_server):
        root = store()
        got = values(self.years([2000, 2001, 2002]))
        assert erddap_server.asked == [("coraltemp", [2000, 2001, 2002], [3, 4, 54, 55])]
        assert len(got.time) == 34
        kept = entries(root)
        # 2002 has only ten months, so it is not kept
        assert sorted(x["year"] for x in kept) == [2000, 2001]
        assert {tuple(x["box"]) for x in kept} == {(3, 4, 54, 55)}
        assert {x["url"] for x in kept} == {CORALTEMP_URL}

    def test_what_is_kept_is_found_without_the_server(self, store, erddap_server):
        store()
        first = values(self.years([2000, 2001]))
        erddap_server.asked.clear()
        erddap_server.down = True
        store()
        again = values(self.years([2000, 2001]))
        assert erddap_server.asked == []
        np.testing.assert_array_equal(again.sea_surface_temperature.values, first.sea_surface_temperature.values)

    def test_only_the_years_missing_are_asked_for(self, store, erddap_server):
        store()
        self.years([2000])
        erddap_server.asked.clear()
        got = values(self.years([2000, 2001]))
        assert [x[1] for x in erddap_server.asked] == [[2001]]
        assert len(got.time) == 24

    def test_a_wider_area_is_asked_for_again_covering_both(self, store, erddap_server):
        root = store()
        self.years([2000])
        erddap_server.asked.clear()
        data_store.gridded(self.comparison(), CORALTEMP_URL, False, (0.5, 3.5, 52.2, 54.4), "all", years=[2000])
        assert [x[2] for x in erddap_server.asked] == [[0, 4, 52, 55]]
        assert [tuple(x["box"]) for x in entries(root)] == [(0, 4, 52, 55)]

    def test_a_server_that_is_down_and_nothing_kept_fails(self, store, erddap_server):
        store()
        erddap_server.down = True
        with pytest.raises(ConnectionError):
            self.years([2000])

    def test_it_is_a_built_in_dataset_the_store_keeps(self):
        assert data_store.keeps(self.comparison())
        assert "coraltemp" in data_store.BY_YEAR
        assert "coraltemp" not in data_store.DOWNLOADS
        assert "coastwatch.pfeg.noaa.gov" in data_store.BUILTIN_HOSTS


OSTIA_URL = find_recipe({"temperature": "ostia"})["obs_path"]


class FakeCopernicus(FakeErddap):
    """cmems.fetch and cmems.years: an OSTIA-like file of monthly means of the
    years and box asked for, to October 2002, and what was asked."""

    def fetch(self, dataset, wanted, box):
        ds = super().fetch(dataset, wanted, box)
        ds.rename({"sea_surface_temperature": "analysed_sst"})
        ds.run()
        return ds


class TestOstia:
    """OSTIA is asked of Copernicus Marine for the model's box, a year at a
    time (oceanval.cmems), and kept a year at a time like CoralTemp. The two
    take the same way through the store (data_store._gridded_by_year) but for
    the server asked, so what the store does with the years is TestCoralTemp's."""

    @staticmethod
    def comparison():
        return {"builtin": "ostia", "obs_variable": "analysed_sst", "recipe": True}

    @pytest.fixture
    def copernicus(self, monkeypatch, tmp_path):
        fake = FakeCopernicus(str(tmp_path))
        monkeypatch.setattr(data_store.cmems, "fetch", fake.fetch)
        monkeypatch.setattr(data_store.cmems, "years", fake.years)
        # nothing of it is asked of ERDDAP, read over thredds or downloaded
        monkeypatch.setattr(data_store.erddap, "fetch", boom)
        monkeypatch.setattr(nc, "open_thredds", boom)
        monkeypatch.setattr(nc, "open_url", boom)
        return fake

    def years(self, years):
        return data_store.gridded(self.comparison(), OSTIA_URL, False, MODEL_BOX, "all", years=list(years))

    def test_the_years_are_asked_for_in_the_box_and_kept(self, store, copernicus):
        root = store()
        got = values(self.years([2000, 2001, 2002]))
        assert copernicus.asked == [("ostia", [2000, 2001, 2002], [3, 4, 54, 55])]
        assert len(got.time) == 34
        kept = entries(root)
        # 2002 has only ten months, so it is not kept
        assert sorted(x["year"] for x in kept) == [2000, 2001]
        assert {x["url"] for x in kept} == {OSTIA_URL}
        assert {x["dataset"] for x in kept} == {"ostia"}

    def test_it_is_a_built_in_dataset_the_store_keeps(self):
        assert data_store.keeps(self.comparison())
        assert "ostia" in data_store.BY_YEAR and "ostia" in data_store.GRIDDED
        assert "ostia" not in data_store.DOWNLOADS
        assert "data.marine.copernicus.eu" in data_store.BUILTIN_HOSTS


class TestServerLimits:
    @pytest.fixture
    def web(self):
        import http.server

        replies = {"code": 200}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(replies["code"])
                self.end_headers()

            def log_message(self, *args):
                pass

        httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        yield replies, f"http://127.0.0.1:{httpd.server_port}/file.nc"
        httpd.shutdown()
        httpd.server_close()

    @pytest.mark.parametrize("code,limits", [(200, False), (404, False), (429, True), (503, True)])
    def test_only_a_server_turning_requests_away_limits(self, web, code, limits):
        replies, url = web
        replies["code"] = code
        assert data_store._server_limits(url) is limits

    def test_a_server_that_cannot_be_reached_is_not_decided_on(self):
        assert data_store._server_limits("http://127.0.0.1:1/file.nc") is False


# --------------------------------------------------------------------------
# a matchup


def _matchup(vertical=False, **kwargs):
    oceanval.reset()
    session_info["failed_gridded"] = []
    session_info["end_messages"] = []
    oceanval.add_gridded_comparison(
        name="nitrate", model_variable="N3_n", recipe={"nitrate": "woa23"}, file_check=False,
        vertical=vertical,
    )
    if vertical:
        kwargs["thickness"] = "data/example/e3t.nc"
    # overwrite, as every call is to be made afresh: by default one already made is kept
    oceanval.matchup(sim_dir="data/example", start=2000, end=2000, ask=False, cores=1,
                     overwrite=True, **kwargs)
    layer = "vertical" if vertical else "surface"
    with xr.open_dataset(f"oceanval_matchups/gridded/nitrate/WOA23_nitrate_{layer}.nc") as ds:
        found = ds.load()
    # a matchup with something in it, or the same would mean nothing
    assert int(found.observation.notnull().sum()) > 0
    assert int(found.model.notnull().sum()) > 0
    return found


@pytest.fixture
def clean_matchups():
    shutil.rmtree("oceanval_matchups", ignore_errors=True)
    yield
    shutil.rmtree("oceanval_matchups", ignore_errors=True)
    oceanval.reset()
    data_store.start(None)


class TestMatchup:
    def test_the_matchup_is_the_same_from_the_store(self, server, tmp_path, clean_matchups, capsys):
        # with a store set, data_store=False leaves it alone
        user_settings.save({"data_store": str(tmp_path), "data_store_use": "always"})
        without = _matchup(data_store=False)
        assert len(server.opened) > 0
        assert only_the_marker(tmp_path / "oceanval_datastore")

        first = _matchup()
        assert len(entries(data_store.root(tmp_path))) == 12
        xr.testing.assert_equal(without, first)

        # the server is down, but nothing is asked of it
        server.opened.clear()
        server.down = True
        capsys.readouterr()
        second = _matchup()
        assert server.opened == []
        assert session_info["failed_gridded"] == []
        assert "WOA23 nitrate: taken from your data store" in capsys.readouterr().out
        xr.testing.assert_equal(without, second)

    def test_the_water_column_is_the_same_from_the_store(self, server, tmp_path, clean_matchups):
        without = _matchup(vertical=True, data_store=False)
        user_settings.save({"data_store": str(tmp_path)})
        first = _matchup(vertical=True)
        root = data_store.root(tmp_path)
        assert {x["levels"] for x in entries(root)} == {"all"}
        xr.testing.assert_equal(without, first)
        server.opened.clear()
        server.down = True
        second = _matchup(vertical=True)
        assert server.opened == []
        xr.testing.assert_equal(without, second)

    def test_a_limited_thredds_server_gives_the_same_matchup_by_download(
        self, server, fine_cobe_file, tmp_path, clean_matchups
    ):
        server.limited = True
        # the example model is smaller than a cell of the one degree file
        server.cobe_file = fine_cobe_file
        for data_store_arg in (False, None):
            oceanval.reset()
            session_info["failed_gridded"] = []
            session_info["end_messages"] = []
            oceanval.add_gridded_comparison(
                name="temperature", model_variable="votemper", recipe={"temperature": "cobe2"},
                file_check=False,
            )
            if data_store_arg is None:
                user_settings.save({"data_store": str(tmp_path)})
            oceanval.matchup(sim_dir="data/example", start=2000, end=2001, ask=False, cores=1,
                             overwrite=True, data_store=data_store_arg)
            with xr.open_dataset("oceanval_matchups/gridded/temperature/COBE2_temperature_surface.nc") as ds:
                found = ds.load()
            assert int(found.observation.notnull().sum()) > 0
            assert session_info["failed_gridded"] == []
        assert server.opened == []
        assert server.downloaded == [COBE2_DOWNLOAD] * 2
        # and kept, under the thredds address
        kept = entries(data_store.root(tmp_path))
        assert sorted(x["year"] for x in kept) == [2000, 2001]
        assert {x["url"] for x in kept} == {COBE2_URL}

    def test_data_store_must_be_none_or_false(self, clean_matchups):
        with pytest.raises(ValueError, match="data_store must be None"):
            oceanval.matchup(sim_dir="data/example", start=2000, end=2000, ask=False, cores=1,
                             data_store="/data")

    def test_your_own_data_at_the_same_address_is_not_kept(self, server, tmp_path, clean_matchups):
        user_settings.save({"data_store": str(tmp_path)})
        oceanval.reset()
        oceanval.add_gridded_comparison(
            name="nitrate", model_variable="N3_n", obs_path=WOA_URLS, obs_variable="n_an",
            source="mine", thredds=True, climatology=True, file_check=False,
        )
        oceanval.matchup(sim_dir="data/example", start=2000, end=2000, ask=False, cores=1)
        assert os.path.exists("oceanval_matchups/gridded/nitrate/mine_nitrate_surface.nc")
        assert only_the_marker(tmp_path / "oceanval_datastore")

    def test_a_recipe_given_other_data_is_not_kept(self):
        oceanval.reset()
        oceanval.add_gridded_comparison(
            name="nitrate", model_variable="N3_n", recipe={"nitrate": "woa23"},
            obs_path="data/evaldata/gridded/nws/temperature", file_check=False,
        )
        from oceanval.parsers import definitions

        assert definitions["nitrate"].gridded_comparisons["WOA23"]["builtin"] is None
        oceanval.reset()
        oceanval.add_gridded_comparison(name="nitrate", model_variable="N3_n",
                                        recipe={"nitrate": "woa23"}, file_check=False)
        assert definitions["nitrate"].gridded_comparisons["WOA23"]["builtin"] == "woa23"
        oceanval.reset()


# --------------------------------------------------------------------------
# ICES data

TEMP = "Temperature (TEMPPR01_UPAA) [degC]"
NTRA = "Nitrate (NTRAZZXX_UPOX) [umol/l]"
DEPTH = "Depth (ADEPZZ01_ULAA) [m]"
HEADER = ["Cruise", "Station", "Type", ices.TIME_COLUMN, ices.LON_COLUMN, ices.LAT_COLUMN,
          DEPTH, f"QV:ODV:{DEPTH}", TEMP, f"QV:ODV:{TEMP}", NTRA, f"QV:ODV:{NTRA}"]


def _station(time, lon, lat, temp, ntra):
    return ["26DA", "0003", "B", time, lon, lat, 5.0, 0, temp, 0, ntra, 0]


# what ICES has: stations over the years, some on the edges of boxes
ICES_ROWS = [
    _station("1999-06-01T10:00Z", 3.5, 54.5, 9.0, 4.0),
    _station("2000-03-04T13:38Z", 3.6853, 54.8707, 8.5, 5.5),
    _station("2000-07-01T12:00Z", 3.2, 54.1, 15.1, 1.0),
    _station("2001-02-02T08:00Z", 3.0, 54.0, 6.2, 9.0),
    _station("2001-12-31T24:00Z", 3.4, 54.4, 7.7, 8.8),
    _station("2002-05-05T05:05Z", 9.5, 58.5, 10.0, 3.3),
    _station("2003-08-08T08:08Z", 3.3, 54.3, 17.0, 0.4),
]


class FakeIcesApi:
    """The ICES API: exports cut by ICES to the years and box asked for."""

    def __init__(self, rows):
        self.rows = rows
        self.asked = []
        self.down = False

    def start_job(self, session, criteria):
        if self.down:
            raise ConnectionError("ocean.ices.dk could not be reached")
        self.asked.append((criteria["dataset"], criteria["dateFrom"][:4], criteria["dateTo"][:4],
                           criteria["longitudeWest"], criteria["longitudeEast"],
                           criteria["latitudeSouth"], criteria["latitudeNorth"]))
        return json.dumps(criteria)

    def wait_for_job(self, session, job_id):
        return True

    def export(self, criteria):
        import io
        import zipfile

        rows = [
            x for x in self.rows
            if criteria["dateFrom"][:4] <= x[3][:4] <= criteria["dateTo"][:4]
            and criteria["longitudeWest"] <= x[4] <= criteria["longitudeEast"]
            and criteria["latitudeSouth"] <= x[5] <= criteria["latitudeNorth"]
        ]
        lines = ["//comment", ",".join(HEADER)] + [",".join(str(y) for y in x) for x in rows]
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as zf:
            zf.writestr("data.csv", "\n".join(lines))
        return buffer.getvalue()

    def session(self):
        fake = self

        class Response:
            def __init__(self, content):
                self.content = content

            def raise_for_status(self):
                pass

        class Session:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def get(self, url, timeout):
                return Response(fake.export(json.loads(url.rsplit("/", 1)[1])))

        return Session()


@pytest.fixture(autouse=True)
def _no_kept_ices_years():
    ices.clear_kept()
    yield
    ices.clear_kept()


@pytest.fixture
def ices_api(monkeypatch):
    fake = FakeIcesApi(ICES_ROWS)
    monkeypatch.setattr(ices, "_start_job", fake.start_job)
    monkeypatch.setattr(ices, "_wait_for_job", fake.wait_for_job)
    monkeypatch.setattr(ices.requests, "Session", fake.session)
    return fake


NITRATE = {"parameter": "NTRAZZXX", "dataset": "ICE"}
BOX = ([3.0, 3.7], [54.0, 54.9])


class TestIces:
    def test_without_a_store_the_download_is_as_before(self, ices_api):
        data_store.start(None)
        df = ices.download_point_data(NITRATE, 2000, 2001, *BOX)
        assert ices_api.asked == [("ICE", "2000", "2001", 3.0, 3.7, 54.0, 54.9)]
        assert sorted(df.observation) == [1.0, 5.5, 8.8, 9.0]

    def test_the_store_gives_what_the_download_gives(self, ices_api, store):
        data_store.start(None)
        direct = ices.download_point_data(NITRATE, 2000, 2001, *BOX)
        ices_api.asked.clear()
        root = store()
        stored = ices.download_point_data(NITRATE, 2000, 2001, *BOX)
        # asked for a box rounded out to whole degrees
        assert ices_api.asked == [("ICE", "2000", "2001", 3.0, 4.0, 54.0, 55.0)]
        pd.testing.assert_frame_equal(direct, stored)
        assert sorted(x["year"] for x in entries(root)) == [2000, 2001]
        assert all(x["file"].startswith("ices/") for x in entries(root))

        ices_api.asked.clear()
        store()
        again = ices.download_point_data(NITRATE, 2000, 2001, *BOX)
        assert ices_api.asked == []
        pd.testing.assert_frame_equal(direct, again)

    def test_one_export_serves_every_variable(self, ices_api, store):
        store()
        ices.download_point_data(NITRATE, 2000, 2001, *BOX)
        ices_api.asked.clear()
        temperature = ices.download_point_data({"parameter": "TEMPPR01", "dataset": "ICE"}, 2000, 2001, *BOX)
        assert ices_api.asked == []
        assert sorted(temperature.observation) == [6.2, 7.7, 8.5, 15.1]

    def test_a_smaller_box_and_fewer_years_are_taken_from_the_store(self, ices_api, store):
        store()
        ices.download_point_data(NITRATE, 2000, 2001, *BOX)
        ices_api.asked.clear()
        store()
        df = ices.download_point_data(NITRATE, 2001, 2001, [3.1, 3.5], [54.2, 54.5])
        assert ices_api.asked == []
        assert sorted(df.observation) == [8.8]

    def test_only_the_years_missing_are_downloaded(self, ices_api, store):
        store()
        ices.download_point_data(NITRATE, 2000, 2001, *BOX)
        ices_api.asked.clear()
        store()
        df = ices.download_point_data(NITRATE, 1999, 2003, *BOX)
        assert [x[:3] for x in ices_api.asked] == [("ICE", "1999", "1999"), ("ICE", "2002", "2003")]
        assert sorted(df.observation) == [0.4, 1.0, 4.0, 5.5, 8.8, 9.0]

    def test_years_are_asked_for_in_chunks_that_are_smaller_for_ctd(self, ices_api, store):
        data_store.start(None)
        ices.download_point_data({"parameter": "TEMPPR01", "dataset": ["CTD", "ICE"]}, 1999, 2003, *BOX)
        asked = sorted((x[0], x[1], x[2]) for x in ices_api.asked)
        assert asked == [("CTD", "1999", "2002"), ("CTD", "2003", "2003"), ("ICE", "1999", "2003")]

    def test_without_a_store_variables_share_the_years_downloaded(self, ices_api):
        data_store.start(None)
        temperature = {"parameter": "TEMPPR01", "dataset": "ICE"}
        first = ices.download_point_data(temperature, 2000, 2001, *BOX)
        ices_api.asked.clear()
        nitrate = ices.download_point_data(NITRATE, 2000, 2001, *BOX)
        assert ices_api.asked == []
        assert sorted(first.observation) == [6.2, 7.7, 8.5, 15.1]
        assert sorted(nitrate.observation) == [1.0, 5.5, 8.8, 9.0]
        # only the years not held are asked for
        ices.download_point_data(NITRATE, 2000, 2003, *BOX)
        assert [x[:3] for x in ices_api.asked] == [("ICE", "2002", "2003")]
        # a new run forgets them
        data_store.start(None)
        ices_api.asked.clear()
        ices.download_point_data(NITRATE, 2000, 2001, *BOX)
        assert len(ices_api.asked) == 1

    def test_chunks_done_before_a_failure_are_kept(self, ices_api, store, monkeypatch):
        root = store()
        monkeypatch.setattr(ices, "PARALLEL_JOBS", 1)
        monkeypatch.setitem(ices.CHUNK_YEARS, "ICE", 1)
        start = ices_api.start_job

        def failing(session, criteria):
            if criteria["dateFrom"][:4] == "2002":
                raise ConnectionError("ocean.ices.dk could not be reached")
            return start(session, criteria)

        monkeypatch.setattr(ices, "_start_job", failing)
        with pytest.raises(ConnectionError):
            ices.download_point_data(NITRATE, 2000, 2003, *BOX)
        assert sorted(x["year"] for x in entries(root)) == [2000, 2001]

    def test_a_year_without_data_is_kept_as_one(self, ices_api, store):
        root = store()
        ices.download_point_data(NITRATE, 2002, 2002, *BOX)
        assert [(x["year"], x["rows"], x["file"]) for x in entries(root)] == [(2002, 0, None)]
        ices_api.asked.clear()
        store()
        assert len(ices.download_point_data(NITRATE, 2002, 2002, *BOX)) == 0
        assert ices_api.asked == []

    def test_a_larger_box_is_downloaded_again(self, ices_api, store):
        root = store()
        ices.download_point_data(NITRATE, 2002, 2002, *BOX)
        ices_api.asked.clear()
        store()
        df = ices.download_point_data(NITRATE, 2002, 2002, [3.0, 9.6], [54.0, 58.6])
        assert len(ices_api.asked) == 1
        assert sorted(df.observation) == [3.3]
        # the larger box has the smaller one in it, so it replaces it
        assert [x["box"] for x in entries(root)] == [[3, 10, 54, 59]]

    def test_fallback_downloads_every_time_and_falls_back(self, ices_api, store, capsys):
        store("fallback")
        first = ices.download_point_data(NITRATE, 2000, 2001, *BOX)
        ices_api.asked.clear()
        store("fallback")
        ices.download_point_data(NITRATE, 2000, 2001, *BOX)
        assert len(ices_api.asked) == 1

        ices_api.down = True
        store("fallback")
        capsys.readouterr()
        again = ices.download_point_data(NITRATE, 2000, 2001, *BOX)
        pd.testing.assert_frame_equal(first, again)
        assert "COULD NOT DOWNLOAD ICES ICE DATA FOR 2000-2001" in capsys.readouterr().out

    def test_a_failed_download_not_in_the_store_still_fails(self, ices_api, store):
        store()
        ices_api.down = True
        with pytest.raises(ConnectionError):
            ices.download_point_data(NITRATE, 2000, 2001, *BOX)

    def test_ctd_and_bottle_data_are_kept_apart(self, ices_api, store):
        root = store()
        ices.download_point_data({"parameter": "TEMPPR01", "dataset": ["CTD", "ICE"]}, 2000, 2000, *BOX)
        assert sorted(x["dataset"] for x in entries(root)) == ["CTD", "ICE"]


# --------------------------------------------------------------------------
# safety: nothing of yours is ever removed


def record_changes(monkeypatch):
    """Record every file removed, moved or copied to, from anywhere, while
    the test runs."""
    changed = []

    def wrap(module, name, which):
        real = getattr(module, name)

        def recording(*args, **kwargs):
            changed.append((name, os.fspath(args[which])))
            return real(*args, **kwargs)

        monkeypatch.setattr(module, name, recording)

    for name in ("remove", "unlink", "rmdir"):
        wrap(os, name, 0)
    wrap(os, "replace", 1)
    wrap(os, "rename", 1)
    wrap(shutil, "rmtree", 0)
    wrap(shutil, "copyfile", 1)
    return changed


def inside(path, root):
    real, base = os.path.realpath(path), os.path.realpath(root)
    return os.path.commonpath([real, base]) == base


def nctoolkit_temp(path):
    return "nctoolkit" in os.path.basename(path) and path.startswith(("/tmp/", "/var/tmp/", "/usr/tmp/"))


def snapshot(paths):
    return {str(x): (os.lstat(x).st_mtime_ns, x.read_bytes() if not x.is_symlink() else os.readlink(x)) for x in paths}


def groups(report):
    """What a check found, as {key: items}."""
    return {x["key"]: x["items"] for x in report["groups"]}


def tree(root):
    """Everything in a folder, folders included, as it is: names, times, contents."""
    found = {}
    for where, folders, names in os.walk(root):
        for name in folders + names:
            path = os.path.join(where, name)
            info = os.lstat(path)
            body = os.readlink(path) if os.path.islink(path) else (open(path, "rb").read() if os.path.isfile(path) else None)
            found[os.path.relpath(path, root)] = (info.st_mtime_ns, info.st_size, body)
    return found


def write_index(root, **changes):
    path = os.path.join(root, data_store.INDEX)
    with open(path) as handle:
        data = json.load(handle)
    data.update(changes)
    with open(path, "w") as handle:
        json.dump(data, handle)
    return data


def age(path, seconds=3600):
    old = time.time() - seconds
    os.utime(path, (old, old), follow_symlinks=False)


class TestCheck:
    @pytest.fixture
    def kept(self, store, server):
        """A store with WOA23 (12 months), COBE2 (2 years) and an ICES year that had no data in it."""
        root = store()
        data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top")
        data_store.gridded({"builtin": "cobe2", "obs_variable": "sst", "recipe": True}, COBE2_URL, True,
                           (-10.3, 5.2, 45.1, 60.2), "all", years=[2000, 2001])
        data_store._save(root, dict(kind="ices", dataset="ICE", year=2000, box=[3, 4, 54, 55], rows=0),
                         None, None, lambda old: False)
        for where, _, names in os.walk(root):
            for name in names:
                age(os.path.join(where, name))
        return pathlib.Path(root)

    def test_a_store_with_nothing_wrong_is_all_clear(self, kept):
        report = data_store.check(kept)
        assert report["groups"] == []
        assert report["problems"] == 0 and report["notes"] == 0
        assert report["pieces"] == 14
        assert report["bytes"] == data_store.size(kept)

    def test_an_empty_store_is_all_clear(self, store):
        root = store()
        assert data_store.check(root)["groups"] == []

    def test_a_folder_that_is_not_there_is_refused(self, tmp_path):
        with pytest.raises(ValueError, match="nothing to check"):
            data_store.check(str(tmp_path / "gone"))

    def test_it_only_looks(self, kept, monkeypatch):
        # a store with something of every kind wrong with it, and nothing changed by looking
        (kept / "mine.txt").write_text("mine")
        (kept / "woa23" / "notes.txt").write_text("mine")
        (kept / "folder").mkdir()
        os.symlink(str(kept / "mine.txt"), str(kept / "link"))
        (kept / ".partial").mkdir(exist_ok=True)
        (kept / ".partial" / ("c" * 32 + ".nc")).write_text("half")
        (kept / "woa23" / ("d" * 32 + ".nc")).write_text("nobody's")
        (kept / data_store.MARKER).unlink()
        data = write_index(kept)
        os.remove(kept / data["entries"][0]["file"])
        for path in [kept / "mine.txt", kept / "woa23" / "notes.txt", kept / ".partial" / ("c" * 32 + ".nc"),
                     kept / "woa23" / ("d" * 32 + ".nc")]:
            age(path)
        before = tree(kept)

        def refuse(name):
            def fail(*args, **kwargs):
                raise AssertionError(f"a check called {name}")
            return fail

        for name in ("_save", "_write", "_mkdir", "_remove", "_tidy", "_locked", "prepare", "start"):
            monkeypatch.setattr(data_store, name, refuse(name))
        for module, name in ((os, "remove"), (os, "unlink"), (os, "rmdir"), (os, "replace"), (os, "rename"),
                             (os, "mkdir"), (os, "makedirs"), (shutil, "rmtree"), (shutil, "move"),
                             (shutil, "copyfile"), (tempfile, "mkstemp")):
            monkeypatch.setattr(module, name, refuse(name))
        report = data_store.check(str(kept))
        assert report["problems"] > 0 and report["notes"] > 0
        monkeypatch.undo()
        assert tree(kept) == before

    def test_pieces_are_what_is_in_the_store(self, kept):
        found, problem = data_store.pieces(str(kept))
        assert problem is None
        assert len(found) == 15  # 14 with a file, and the ICES year that had no data
        woa = [x for x in found if x["dataset"] == "woa23"]
        assert len(woa) == 12 and {x["levels"] for x in woa} == {"top"} and {x["variable"] for x in woa} == {"n_an"}
        assert sorted(x["year"] for x in found if x["dataset"] == "cobe2") == [2000, 2001]
        ices_year = [x for x in found if x["kind"] == "ices"]
        assert len(ices_year) == 1 and ices_year[0]["rows"] == 0
        # a piece whose file has gone is not one
        data = write_index(kept)
        os.remove(kept / data["entries"][0]["file"])
        assert len(data_store.pieces(str(kept))[0]) == len(found) - 1

    def test_pieces_of_a_store_that_cannot_be_read_or_is_not_there(self, kept, tmp_path):
        assert data_store.pieces(str(tmp_path / "gone")) == ([], None)
        (kept / data_store.INDEX).write_text("{ not json")
        found, problem = data_store.pieces(str(kept))
        assert found == [] and problem
        (kept / data_store.INDEX).write_text(json.dumps({"version": 99, "entries": []}))
        assert data_store.pieces(str(kept))[1]

    def test_pieces_only_look(self, kept, monkeypatch):
        before = tree(kept)

        def refuse(name):
            def fail(*args, **kwargs):
                raise AssertionError(f"pieces called {name}")
            return fail

        for name in ("_save", "_write", "_mkdir", "_remove", "_tidy", "_locked", "prepare", "start", "_say"):
            monkeypatch.setattr(data_store, name, refuse(name))
        for module, name in ((os, "remove"), (os, "unlink"), (os, "rmdir"), (os, "replace"), (os, "rename"),
                             (os, "mkdir"), (os, "makedirs"), (shutil, "rmtree"), (shutil, "move"),
                             (shutil, "copyfile"), (tempfile, "mkstemp")):
            monkeypatch.setattr(module, name, refuse(name))
        assert len(data_store.pieces(str(kept))[0]) == 15
        monkeypatch.undo()
        assert tree(kept) == before

    def test_pieces_of_a_damaged_index_only_look_too(self, kept, monkeypatch):
        (kept / data_store.INDEX).write_text("{ not json")
        before = tree(kept)
        monkeypatch.setattr(data_store, "_say", lambda *a, **k: (_ for _ in ()).throw(AssertionError("said")))
        monkeypatch.setattr(data_store, "_write", lambda *a, **k: (_ for _ in ()).throw(AssertionError("wrote")))
        assert data_store.pieces(str(kept))[1]
        monkeypatch.undo()
        assert tree(kept) == before

    def test_a_missing_file(self, kept):
        data = write_index(kept)
        gone = data["entries"][3]["file"]
        os.remove(kept / gone)
        found = groups(data_store.check(kept))
        assert len(found["missing"]) == 1 and gone in found["missing"][0]
        assert "WOA23" in found["missing"][0]
        assert set(found) == {"missing"}

    def test_a_file_that_is_not_the_size_it_was(self, kept):
        data = write_index(kept)
        name = data["entries"][0]["file"]
        with open(kept / name, "ab") as handle:
            handle.write(b"x")
        found = groups(data_store.check(kept))
        assert "may be damaged" in found["missing"][0]

    def test_a_piece_without_data_is_not_a_missing_file(self, kept):
        report = data_store.check(kept)
        assert report["groups"] == []
        assert any(x.get("file") is None for x in json.load(open(kept / data_store.INDEX))["entries"])

    @pytest.mark.parametrize("name", ["../mine.nc", "woa23/mine.nc", "cobe2/" + "a" * 32 + ".nc", "/etc/passwd", 5])
    def test_an_entry_naming_a_file_that_is_not_a_piece(self, kept, name):
        data = write_index(kept)
        data["entries"][0]["file"] = name
        write_index(kept, entries=data["entries"])
        found = groups(data_store.check(kept))
        assert len(found["named"]) == 1 and "never used or removed" in found["named"][0]

    def test_two_entries_for_one_file_or_id(self, kept):
        data = write_index(kept)
        data["entries"][1]["file"] = data["entries"][0]["file"]
        data["entries"][2]["id"] = data["entries"][3]["id"]
        write_index(kept, entries=data["entries"])
        found = groups(data_store.check(kept))
        assert len(found["shared"]) == 2
        assert any("The file" in x for x in found["shared"]) and any("The id" in x for x in found["shared"])

    def test_a_replaced_piece_whose_file_is_a_live_one(self, kept):
        data = write_index(kept)
        write_index(kept, retired=[{"file": data["entries"][0]["file"], "bytes": 1, "retired": time.time()}])
        found = groups(data_store.check(kept))
        assert "waiting to be removed" in found["shared"][0]

    def test_data_held_twice(self, kept):
        data = write_index(kept)
        first = dict(data["entries"][0])
        # the same file of the server, for an area inside the one it already has, in a file of its own
        shutil.copyfile(kept / first["file"], kept / "woa23" / ("e" * 32 + ".nc"))
        twin = dict(first, id="e" * 32, file="woa23/" + "e" * 32 + ".nc", box=[3, 4, 54, 55])
        write_index(kept, entries=data["entries"] + [twin])
        found = groups(data_store.check(kept))
        assert len(found["duplicate"]) == 1
        assert "is inside" in found["duplicate"][0]
        assert set(found) == {"duplicate"}

    def test_data_held_twice_when_levels_cover_it(self, kept):
        data = write_index(kept)
        first = dict(data["entries"][0], levels="all")
        shutil.copyfile(kept / first["file"], kept / "woa23" / ("f" * 32 + ".nc"))
        twin = dict(first, id="f" * 32, file="woa23/" + "f" * 32 + ".nc", levels="top")
        entries_ = [first] + data["entries"][1:] + [twin]
        write_index(kept, entries=entries_)
        assert len(groups(data_store.check(kept))["duplicate"]) == 1

    def test_pieces_that_overlap_are_a_note(self, kept):
        data = write_index(kept)
        first = dict(data["entries"][0], box=[0, 10, 50, 60])
        shutil.copyfile(kept / first["file"], kept / "woa23" / ("1" * 32 + ".nc"))
        other = dict(first, id="1" * 32, file="woa23/" + "1" * 32 + ".nc", box=[5, 15, 55, 65])
        write_index(kept, entries=[first] + data["entries"][1:] + [other])
        report = data_store.check(kept)
        assert set(groups(report)) == {"overlap"}
        assert report["problems"] == 0 and report["notes"] == 1

    def test_pieces_of_different_years_or_files_are_not_duplicates(self, kept):
        # the 12 months and 2 years, all with the same area, are not
        assert data_store.check(kept)["groups"] == []

    def test_an_index_that_cannot_be_read(self, kept):
        (kept / data_store.INDEX).write_text("{ not json")
        report = data_store.check(kept)
        assert set(groups(report)) == {"index"}
        assert "could not be read" in groups(report)["index"][0]

    def test_files_and_no_index(self, kept):
        (kept / data_store.INDEX).unlink()
        found = groups(data_store.check(kept))
        assert "no oceanval_data_store.json" in found["index"][0]

    def test_an_entry_that_is_not_one_or_has_no_area(self, kept):
        data = write_index(kept)
        data["entries"][0]["box"] = "global"
        write_index(kept, entries=data["entries"] + ["rubbish", 4])
        found = groups(data_store.check(kept))
        assert len(found["index"]) == 3

    def test_what_is_not_oceanvals(self, kept):
        (kept / "mine.txt").write_text("mine")
        (kept / "woa23" / "mine.nc").write_text("mine")
        (kept / "folder").mkdir()
        (kept / "woa23" / "inner").mkdir()
        os.symlink(str(kept / "mine.txt"), str(kept / "link"))
        found = groups(data_store.check(kept))["not_ours"]
        joined = "\n".join(found)
        for expected in ("mine.txt", "woa23/mine.nc", "folder/ (a folder)", "woa23/inner/ (a folder)", "link (a link)"):
            assert expected in joined, expected
        assert len(found) == 5
        # and none of it is touched
        assert (kept / "mine.txt").read_text() == "mine"

    def test_a_young_file_may_be_a_run_writing_it(self, kept):
        (kept / "woa23" / ("2" * 32 + ".nc")).write_text("being written")
        (kept / ".partial").mkdir(exist_ok=True)
        (kept / ".partial" / ("3" * 32 + ".nc")).write_text("being written")
        assert data_store.check(kept)["groups"] == []

    def test_piece_files_that_are_not_in_the_index(self, kept):
        path = kept / "woa23" / ("4" * 32 + ".nc")
        path.write_bytes(b"x" * 2048)
        age(path)
        report = data_store.check(kept)
        assert set(groups(report)) == {"orphan"}
        assert "2.0 KB" in groups(report)["orphan"][0]
        assert report["problems"] == 0

    def test_what_a_download_left_behind_and_replaced_pieces_are_notes(self, kept):
        left = kept / ".partial" / ("5" * 32 + ".nc")
        left.parent.mkdir(exist_ok=True)
        left.write_text("half")
        age(left)
        piece = kept / "woa23" / ("6" * 32 + ".nc")
        piece.write_text("old")
        age(piece)
        write_index(kept, retired=[{"file": "woa23/" + "6" * 32 + ".nc", "bytes": 3, "retired": time.time()}])
        report = data_store.check(kept)
        assert set(groups(report)) == {"leftover"}
        assert len(groups(report)["leftover"]) == 2
        assert report["problems"] == 0 and report["notes"] == 2

    def test_a_missing_marker_is_a_note(self, kept):
        (kept / data_store.MARKER).unlink()
        report = data_store.check(kept)
        assert set(groups(report)) == {"marker"} and report["problems"] == 0

    @pytest.mark.parametrize(
        "change",
        [
            {"dataset": "mydata"},
            {"kind": "own"},
            {"url": "/data/me/obs/n01.nc"},
            {"url": "https://example.org/thredds/dodsC/mine.nc"},
            {"url": None},
        ],
    )
    def test_an_entry_that_is_not_built_in_data(self, kept, change):
        data = write_index(kept)
        data["entries"][0].update(change)
        write_index(kept, entries=data["entries"])
        found = groups(data_store.check(kept))
        assert len(found["not_builtin"]) == 1

    def test_the_built_in_sources_are_all_on_the_list(self):
        from oceanval.create_recipes import RECIPE_CATALOGUE

        hosts = set()
        for recipe in RECIPE_CATALOGUE:
            if recipe["recipe"] not in data_store.GRIDDED:
                continue
            found = find_recipe({recipe["variable"]: recipe["recipe"]}, start=2000, end=2001)
            paths = found["obs_path"]
            for path in [paths] if isinstance(paths, str) else paths:
                if str(path).startswith("http"):
                    hosts.add(urllib.parse.urlparse(path).hostname)
        assert hosts and hosts <= set(data_store.BUILTIN_HOSTS)
        # and the ones the store falls back to
        for found in data_store.DOWNLOADS.values():
            addresses = [*found, *found.values()]
            assert {urllib.parse.urlparse(x).hostname for x in addresses} <= set(data_store.BUILTIN_HOSTS)

    def test_a_long_list_is_cut_short_and_counted(self, kept):
        for number in range(30):
            (kept / f"mine{number}.txt").write_text("mine")
        report = data_store.check(kept)
        group = report["groups"][0]
        assert group["count"] == 30 and report["problems"] == 30
        assert len(group["items"]) == data_store.CHECK_LISTED + 1
        assert group["items"][-1] == "and 10 more"

    def test_the_reply_is_of_the_folder_saved(self, kept, tmp_path):
        status, reply = data_store.check_reply({"data_store": str(tmp_path)})
        assert status == 200 and reply["check"]["groups"] == []
        status, reply = data_store.check_reply({"data_store": ""})
        assert status == 400 and "no data store" in reply["error"]
        status, reply = data_store.check_reply({"data_store": str(tmp_path / "gone")})
        assert status == 400 and not reply["ok"]


class TestNothingOfYoursIsRemoved:
    def test_a_store_among_your_files_with_a_damaged_index(self, tmp_path, server, monkeypatch, store):
        parent = tmp_path / "work"
        parent.mkdir()
        root = data_store.prepare(parent)
        hex1, hex2 = "a" * 32, "b" * 32
        # your files: beside the store, in a folder beside it, and in the store
        (parent / "user.nc").write_text("mine")
        (parent / "notes.txt").write_text("mine too")
        (parent / "other").mkdir()
        (parent / "other" / f"{hex2}.nc").write_text("named like a piece, outside")
        os.makedirs(os.path.join(root, "woa23"))
        mine = tmp_path / "work" / "oceanval_datastore" / "woa23" / "mine.nc"
        mine.write_text("kept in the store by hand")
        # links in the store, named like pieces, out to your files
        os.symlink(parent / "user.nc", os.path.join(root, "woa23", f"{hex1}.nc"))
        os.symlink(parent / "other", os.path.join(root, "occci"))
        yours = [parent / "user.nc", parent / "notes.txt", parent / "other" / f"{hex2}.nc", mine,
                 tmp_path / "work" / "oceanval_datastore" / "woa23" / f"{hex1}.nc",
                 tmp_path / "work" / "oceanval_datastore" / "occci"]
        before = snapshot(yours)

        names = ["../user.nc", str(parent / "user.nc"), "woa23/../../user.nc", "woa23/mine.nc",
                 f"woa23/{hex1}.nc", f"occci/{hex2}.nc", "", None, 3, "woa23/"]
        damaged = [
            {"kind": "gridded", "dataset": "woa23", "url": url, "variable": "n_an", "year": None,
             "levels": "top", "box": [3, 4, 54, 55], "file": name}
            for url in WOA_URLS for name in names
        ]
        with open(os.path.join(root, data_store.INDEX), "w") as handle:
            json.dump({"version": 1, "entries": damaged,
                       "retired": [{"file": x, "retired": 0} for x in names]}, handle)

        changed = record_changes(monkeypatch)
        # every way the store changes: runs that tidy it, add to it, replace
        # what it has, fall back on it, keep ICES data, and tidy it a day later
        store("always", folder=parent)
        data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top")
        store("fallback", folder=parent)
        data_store.gridded(woa_comparison(), WOA_URLS, True, (-2.5, -1.2, 55.1, 56.3), "all")
        server.down = True
        store("fallback", folder=parent)
        data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "all")
        rows = pd.DataFrame({ices.TIME_COLUMN: ["2000-01-01"], ices.LON_COLUMN: ["3.5"], ices.LAT_COLUMN: ["54.5"]})
        data_store.ices(["ICE"], 2000, 2000, [3.1, 3.4], [54.1, 54.4], lambda wanted: [{2000: rows}])
        monkeypatch.setattr(data_store, "_now", lambda: __import__("time").time() + 3 * 86400)
        store("always", folder=parent)

        assert snapshot(yours) == before
        # the pieces replaced were removed, a day on, while this was watched
        assert any(
            name == "remove" and data_store.PIECE_NAME.match(os.path.relpath(path, root))
            for name, path in changed
        )
        assert retired(root) == []
        for name, path in changed:
            assert inside(path, root) or nctoolkit_temp(path), (name, path)
            if name in ("remove", "unlink"):
                assert data_store.PIECE_NAME.match(os.path.relpath(path, root)) or any(
                    x.match(os.path.relpath(path, root)) for x in data_store.LEFTOVER_NAMES
                ) or nctoolkit_temp(path), path
            assert name not in ("rmdir", "rmtree"), path

    def test_a_file_in_the_store_not_named_by_oceanval_is_neither_used_nor_removed(self, store, server, monkeypatch):
        root = store()
        os.makedirs(os.path.join(root, "woa23"))
        mine = os.path.join(root, "woa23", "mine.nc")
        shutil.copyfile(server.woa_files[1], mine)
        with open(os.path.join(root, data_store.INDEX), "w") as handle:
            json.dump({"version": 1, "entries": [
                {"kind": "gridded", "dataset": "woa23", "url": WOA_URLS[0], "variable": "n_an", "year": None,
                 "levels": "all", "box": [-180, 180, -90, 90], "file": "woa23/mine.nc"}]}, handle)
        assert data_store._entries(root) == []
        data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "all")
        assert WOA_URLS[0] in server.opened
        monkeypatch.setattr(data_store, "_now", lambda: __import__("time").time() + 3 * 86400)
        store()
        assert os.path.exists(mine)


class TestRemove:
    """remove(): what Edit the datastore deletes, and everything it must not."""

    @pytest.fixture
    def held(self, tmp_path):
        """A store in a folder of yours: three years of COBE2, a year of ICES without data and one with."""
        parent = tmp_path / "work"
        parent.mkdir()
        (parent / "user.nc").write_text("mine")
        root = data_store.prepare(parent)
        for year in (2000, 2001, 2002):
            data_store._save(root, dict(kind="gridded", dataset="cobe2", url=COBE2_URL, variable="sst", year=year, levels="all",
                                        box=list(data_store.GLOBAL)),
                             lambda path, year=year: pathlib.Path(path).write_bytes(b"x" * year), ".nc", lambda old: False)
        data_store._save(root, dict(kind="ices", dataset="ICE", year=2000, box=[3, 4, 54, 55], rows=0), None, None, lambda old: False)
        data_store._save(root, dict(kind="ices", dataset="ICE", year=2001, box=[3, 4, 54, 55], rows=1),
                         lambda path: pathlib.Path(path).write_bytes(b"y" * 10), ".csv.gz", lambda old: False)
        return pathlib.Path(root)

    @staticmethod
    def ids(root):
        return {(x["dataset"], x["year"]): x["id"] for x in data_store.pieces(str(root))[0]}

    def test_only_what_is_asked_for_goes(self, held, monkeypatch):
        ids, files = self.ids(held), {x["year"]: x["path"] for x in data_store.pieces(str(held))[0] if x["dataset"] == "cobe2"}
        others = [pathlib.Path(files[2000]), pathlib.Path(files[2002]), held.parent / "user.nc", held / data_store.MARKER]
        before, changed = snapshot(others), record_changes(monkeypatch)
        assert data_store.remove(str(held), [ids["cobe2", 2001], ids["ICE", 2000]]) == {"removed": 2, "bytes": 2001, "left": []}
        assert not os.path.exists(files[2001]) and snapshot(others) == before
        assert set(self.ids(held)) == {("cobe2", 2000), ("cobe2", 2002), ("ICE", 2001)}
        assert [path for name, path in changed if name in ("remove", "unlink")] == [files[2001]]
        assert not any(name in ("rmdir", "rmtree") for name, _ in changed)
        assert retired(held) == []
        assert data_store.check(held)["problems"] == 0

    def test_nothing_goes_for_ids_that_are_not_there(self, held):
        before = tree(held)
        for ids in ([], ["../user.nc", "", None, 3, "*"], [str(held.parent / "user.nc")]):
            assert data_store.remove(str(held), ids)["removed"] == 0
        # (its lock is only a file it holds)
        assert {k: v for k, v in tree(held).items() if ".lock" not in str(k)}.keys() >= {
            k for k in before if ".lock" not in str(k)}
        assert len(self.ids(held)) == 5 and (held.parent / "user.nc").read_text() == "mine"

    def test_a_damaged_index_cannot_reach_your_files(self, held, monkeypatch):
        hex1, hex2 = "a" * 32, "b" * 32
        parent = held.parent
        (parent / "other").mkdir()
        (parent / "other" / f"{hex2}.nc").write_text("named like a piece, outside")
        (held / "woa23").mkdir()
        (held / "woa23" / "mine.nc").write_text("kept in the store by hand")
        os.symlink(parent / "user.nc", held / "woa23" / f"{hex1}.nc")
        os.symlink(parent / "other", held / "occci")
        yours = [parent / "user.nc", parent / "other" / f"{hex2}.nc", held / "woa23" / "mine.nc",
                 held / "woa23" / f"{hex1}.nc", held / "occci"]
        before = snapshot(yours)
        names = ["../user.nc", str(parent / "user.nc"), "woa23/../../user.nc", "woa23/mine.nc", f"woa23/{hex1}.nc",
                 f"occci/{hex2}.nc", "", "woa23/", ".", "..", data_store.INDEX, data_store.MARKER]
        write_index(held, entries=[
            dict(kind="gridded", dataset="woa23", url="u", variable="n_an", year=None, levels="all",
                 box=[3, 4, 54, 55], file=name, id=f"id{i}")
            for i, name in enumerate(names)
        ])
        changed = record_changes(monkeypatch)
        data_store.remove(str(held), [f"id{i}" for i in range(len(names))])
        assert snapshot(yours) == before and (held / data_store.MARKER).exists()
        assert [path for name, path in changed if name in ("remove", "unlink", "rmdir", "rmtree")] == []

    def test_a_folder_that_is_not_a_store_is_refused(self, held, tmp_path):
        ids = list(self.ids(held).values())
        # the same store under another name, a link to it, and a folder of yours of that name
        elsewhere = tmp_path / "elsewhere"
        shutil.copytree(held, elsewhere)
        (tmp_path / "links").mkdir()
        os.symlink(held, tmp_path / "links" / data_store.ROOT_NAME)
        yours = tmp_path / "yours" / data_store.ROOT_NAME
        yours.mkdir(parents=True)
        (yours / "mine.nc").write_text("mine")
        for root in (elsewhere, tmp_path / "links" / data_store.ROOT_NAME, yours, tmp_path / "gone"):
            with pytest.raises(ValueError):
                data_store.remove(str(root), ids)
        assert len(list((elsewhere / "cobe2").iterdir())) == 3 and len(self.ids(held)) == 5
        assert (yours / "mine.nc").exists()

    def test_an_index_that_cannot_be_read_stops_it(self, held):
        ids = list(self.ids(held).values())
        (held / data_store.INDEX).write_text("{ not json")
        with pytest.raises(ValueError, match="nothing was removed"):
            data_store.remove(str(held), ids)
        assert len(list((held / "cobe2").iterdir())) == 3

    def test_the_last_check_stands_without_the_guard(self, held, tmp_path, monkeypatch):
        monkeypatch.setattr(data_store, "_guard", lambda path, root_dir, allow_root=False: path)
        os.symlink(tmp_path / "work" / "user.nc", held / "link.nc")
        for path in (tmp_path / "work" / "user.nc", held / ".." / "user.nc", held / "link.nc", held,
                     tmp_path / "work" / "my_oceanval_datastore_notes.nc"):
            with pytest.raises(data_store.OutsideTheStore):
                data_store._remove(str(path), str(held))
        assert (tmp_path / "work" / "user.nc").read_text() == "mine"

    def test_a_file_another_piece_is_of_is_kept(self, held):
        with open(held / data_store.INDEX) as handle:
            index = json.load(handle)["entries"]
        first = next(x for x in index if x["year"] == 2000 and x["dataset"] == "cobe2")
        write_index(held, entries=index + [dict(first, id="twin")])
        assert data_store.remove(str(held), ["twin"]) == {"removed": 1, "bytes": 0, "left": []}
        assert (held / first["file"]).exists() and self.ids(held)["cobe2", 2000] == first["id"]

    def test_what_could_not_be_deleted_is_tidied_later(self, held, monkeypatch):
        ids = self.ids(held)
        real = os.remove

        def refuse(path, *args, **kwargs):
            if "cobe2" in str(path):
                raise PermissionError("in use")
            return real(path, *args, **kwargs)

        monkeypatch.setattr(os, "remove", refuse)
        reply = data_store.remove(str(held), [ids["cobe2", 2000]])
        assert reply["removed"] == 1 and reply["bytes"] == 0 and len(reply["left"]) == 1
        # the index says nothing that is not so, and the file goes as the next run starts
        assert ("cobe2", 2000) not in self.ids(held) and (held / reply["left"][0]).exists()
        monkeypatch.setattr(os, "remove", real)
        data_store._tidy(str(held))
        assert not (held / reply["left"][0]).exists() and retired(held) == []

    def test_cut_short_the_index_does_not_have_what_went(self, held, monkeypatch):
        ids = self.ids(held)

        def die(path, root_dir):
            raise KeyboardInterrupt

        real = data_store._remove
        monkeypatch.setattr(data_store, "_remove", die)
        with pytest.raises(KeyboardInterrupt):
            data_store.remove(str(held), [ids["cobe2", 2000], ids["cobe2", 2001]])
        monkeypatch.setattr(data_store, "_remove", real)
        assert set(self.ids(held)) == {("cobe2", 2002), ("ICE", 2000), ("ICE", 2001)}
        data_store._tidy(str(held))
        assert len(list((held / "cobe2").iterdir())) == 1


class TestTheStoresFolder:
    def test_a_folder_of_that_name_with_your_files_in_it_is_not_used(self, tmp_path, capsys):
        (tmp_path / "oceanval_datastore").mkdir()
        (tmp_path / "oceanval_datastore" / "mine.txt").write_text("mine")
        with pytest.raises(ValueError, match="OceanVal did not put there"):
            data_store.prepare(tmp_path)
        assert [x.name for x in (tmp_path / "oceanval_datastore").iterdir()] == ["mine.txt"]
        data_store.start({"folder": str(tmp_path), "root": data_store.root(tmp_path), "use": "always"})
        try:
            assert data_store.active() is None
            assert "YOUR DATA STORE CANNOT BE USED" in capsys.readouterr().out
        finally:
            data_store.start(None)
        assert [x.name for x in (tmp_path / "oceanval_datastore").iterdir()] == ["mine.txt"]

    def test_an_empty_folder_of_that_name_is_taken_and_marked(self, tmp_path):
        (tmp_path / "oceanval_datastore").mkdir()
        data_store.prepare(tmp_path)
        assert only_the_marker(tmp_path / "oceanval_datastore")
        assert "OceanVal's data store" in (tmp_path / "oceanval_datastore" / data_store.MARKER).read_text()

    def test_a_store_with_an_index_is_oceanvals(self, tmp_path):
        root = tmp_path / "oceanval_datastore"
        root.mkdir()
        (root / data_store.INDEX).write_text(json.dumps({"version": 1, "entries": []}))
        data_store.prepare(tmp_path)
        assert (root / data_store.MARKER).exists()

    def test_the_marker_is_never_written_over(self, tmp_path):
        root = tmp_path / "oceanval_datastore"
        root.mkdir()
        (root / data_store.MARKER).write_text("as it was")
        data_store.prepare(tmp_path)
        assert (root / data_store.MARKER).read_text() == "as it was"

    @pytest.mark.parametrize("kind", ["file", "link"])
    def test_something_else_of_that_name_is_not_used(self, tmp_path, kind):
        target = tmp_path / "oceanval_datastore"
        if kind == "file":
            target.write_text("mine")
        else:
            (tmp_path / "elsewhere").mkdir()
            os.symlink(tmp_path / "elsewhere", target)
        with pytest.raises(ValueError, match="not a folder"):
            data_store.prepare(tmp_path)
        if kind == "link":
            assert list((tmp_path / "elsewhere").iterdir()) == []

    @pytest.mark.parametrize("cleared", data_store.CLEARED_FOLDERS)
    def test_never_in_a_folder_oceanval_empties(self, tmp_path, oceanvalrc, cleared):
        folder = tmp_path / "run" / cleared / "deeper"
        folder.mkdir(parents=True)
        with pytest.raises(ValueError, match="empties"):
            data_store.prepare(folder)
        with pytest.raises(ValueError, match="empties"):
            user_settings.save({"data_store": str(folder)})
        assert list(folder.iterdir()) == []
        # nor by way of a link
        os.symlink(folder, tmp_path / "link")
        with pytest.raises(ValueError, match="empties"):
            data_store.prepare(tmp_path / "link")


class TestTidying:
    def test_a_write_that_fails_leaves_nothing_behind(self, store, capsys):
        root = store()

        def half_written(path):
            with open(path, "w") as handle:
                handle.write("half")
            raise OSError("No space left on device")

        assert data_store._save(root, dict(kind="ices", dataset="ICE", year=2000, box=[0, 1, 0, 1], rows=1),
                                half_written, ".csv.gz", lambda old: False) is None
        assert os.listdir(os.path.join(root, ".partial")) == []
        assert "No space left on device" in capsys.readouterr().out

    def test_what_was_left_as_it_was_written_goes_once_a_day_old(self, store, monkeypatch):
        root = store()
        os.makedirs(os.path.join(root, ".partial"))
        old = 0
        made = {
            ".partial/" + "c" * 32 + ".nc": True,
            ".partial/" + "d" * 32 + ".csv.gz": True,
            data_store.INDEX + ".abc_12.tmp": True,
            ".write_check.xyz": True,
            ".partial/notes.txt": False,
            "notes.txt": False,
        }
        for name in made:
            path = os.path.join(root, name)
            with open(path, "w") as handle:
                handle.write("x")
            os.utime(path, (old, old))
        fresh = os.path.join(root, ".partial", "e" * 32 + ".nc")
        with open(fresh, "w") as handle:
            handle.write("being written")
        store()
        for name, goes in made.items():
            assert os.path.exists(os.path.join(root, name)) is not goes, name
        assert os.path.exists(fresh)

    def test_a_replaced_piece_goes_a_day_later(self, store, server, monkeypatch):
        root = store()
        data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top")
        old = {x["file"] for x in entries(root)}
        reading = nc.open_data(os.path.join(root, sorted(old)[0]), checks=False)
        store()
        data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "all")
        # another run, still reading what was replaced, can carry on
        reading.subset(variables="n_an")
        reading.run()
        assert {x["file"] for x in retired(root)} == old
        assert all(os.path.exists(os.path.join(root, x)) for x in old)
        # a run an hour on leaves it
        now = __import__("time").time()
        monkeypatch.setattr(data_store, "_now", lambda: now + 3600)
        store()
        assert all(os.path.exists(os.path.join(root, x)) for x in old)
        # a run a day on removes it
        monkeypatch.setattr(data_store, "_now", lambda: now + 86400 + 60)
        store()
        assert not any(os.path.exists(os.path.join(root, x)) for x in old)
        assert retired(root) == []
        assert len(entries(root)) == 12
        assert all(os.path.exists(os.path.join(root, x["file"])) for x in entries(root))

    def test_a_retired_file_still_in_use_is_kept(self, store, server, monkeypatch):
        root = store()
        data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top")
        name = entries(root)[0]["file"]
        with open(os.path.join(root, data_store.INDEX)) as handle:
            index = json.load(handle)
        index["retired"] = [{"file": name, "retired": 0}]
        with open(os.path.join(root, data_store.INDEX), "w") as handle:
            json.dump(index, handle)
        store()
        assert os.path.exists(os.path.join(root, name))
