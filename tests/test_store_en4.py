"""EN4 in the data store: kept a year at a time when it is asked for (Add to the datastore), read by matchups, which never
add it or remove it, and shown and removed in the window. The Met Office is stood in for by zips made here."""

import datetime
import hashlib
import json
import os
import zipfile

import pandas as pd
import pytest
from test_en4 import _profile, _write_month
from test_store_expand import finals, folder, form, request_of, root_of, run  # noqa: F401 - the fixture

from oceanval import app as app_module
from oceanval import data_store, en4, matchup_map, recipes_gui, store_edit, store_expand, store_view, store_viewer

BUILTIN = app_module.BUILTIN_DATASETS
TEMPERATURE = {"name": "temperature", "recipe": "en4"}
SALINITY = {"name": "salinity", "recipe": "en4"}
STRATIFICATION = {"name": "stratification", "recipe": "en4"}
LAST = datetime.date.today().year - 1
BOX = [-10, 0], [45, 55]


@pytest.fixture
def met_office(tmp_path, monkeypatch):
    """The Met Office's zips: "years" is those asked for, "months" how many months a year has (12 unless said) and "down"
    the years that fail."""
    said = {"years": [], "months": {}, "down": set()}
    month_files = {}

    def month_file(year, month):
        if (year, month) not in month_files:
            path = tmp_path / f"month_{year}{month:02d}.nc"
            days = (datetime.date(year, month, 15) - datetime.date(1950, 1, 1)).days + 0.5
            # (nine in one place: more than the maps show)
            _write_month(path, [_profile(lon=-5 + n / 100, days=days + n / 100, temperature=[15.0 + month, 12.0, 10.0])
                                for n in range(9)] + [_profile(lon=100.0, days=days)])
            month_files[year, month] = path
        return month_files[year, month]

    def fetch(year, path):
        said["years"].append(year)
        with zipfile.ZipFile(path, "w") as archive:
            if year in said["down"]:
                raise ConnectionError("the server is down")
            for month in range(1, said["months"].get(year, 12) + 1):
                archive.write(month_file(year, month), f"EN.4.2.2.f.profiles.g10.{year}{month:02d}.nc")

    monkeypatch.setattr(en4, "fetch", fetch)
    en4.clear_kept()
    yield said
    en4.clear_kept()


def held(folder):
    return data_store.pieces(root_of(folder))[0]


def files(folder):
    found = {}
    for where, _, names in os.walk(root_of(folder)):
        for name in names:
            path = os.path.join(where, name)
            if name != ".lock":
                with open(path, "rb") as handle:
                    found[os.path.relpath(path, root_of(folder))] = hashlib.sha256(handle.read()).hexdigest()
    return found


def keep(first, last=None, *datasets):
    done, news = run(request_of(*(datasets or (TEMPERATURE,)), years=(first, last or first), lon=None, lat=None))
    return done, finals(news)["en4"]


def rows(variable="temperature", first=2000, last=2000, **more):
    return en4.download_point_data({"variable": variable}, first, last, *BOX, **more)


def matchup(folder, use="always"):
    """Start a run as a matchup does, with the store or (None) without."""
    en4.clear_kept()
    data_store.start(None if use is None else {"folder": str(folder), "root": root_of(folder), "use": use})


class TestKeeping:
    def test_a_year_is_kept_once_for_all_of_its_variables(self, folder, met_office):
        done, last = keep(2000, 2001, TEMPERATURE, SALINITY, STRATIFICATION)
        assert done and (last["status"], last["saved"], last["total"]) == ("done", 2, 2)
        assert met_office["years"] == [2000, 2001]
        assert sorted((x["year"], x["variable"], x["path"].rsplit(".", 1)[1]) for x in held(folder)) == [
            (2000, "map", "gz"), (2000, "profiles", "zip"), (2001, "map", "gz"), (2001, "profiles", "zip")]
        assert not os.listdir(os.path.join(root_of(folder), ".partial"))
        # and not again
        done, last = keep(2000, 2002)
        assert done and (last["saved"], last["held"]) == (1, 2) and met_office["years"] == [2000, 2001, 2002]

    def test_what_was_done_is_kept_when_the_server_goes_down(self, folder, met_office):
        met_office["down"] = {2001, 2002, 2003, 2004}
        done, last = keep(2000, 2004)
        assert not done and last["status"] == "failed" and "4 of the years could not be downloaded" in last["error"]
        # it is not asked for every year there is
        assert met_office["years"] == [2000, 2001, 2002]
        assert data_store.en4_years(held(folder)) == [2000]
        assert not os.listdir(os.path.join(root_of(folder), ".partial"))

    def test_a_year_without_all_its_months_is_not_kept(self, folder, met_office):
        met_office["months"][LAST] = 11
        done, last = keep(LAST)
        assert not done and f"{LAST} does not have all of its months yet" in last["error"] and held(folder) == []

    def test_a_full_disk_stops_it(self, folder, met_office, monkeypatch):
        def full(year, path):
            met_office["years"].append(year)
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(en4, "fetch", full)
        done, last = keep(2000, 2005)
        assert not done and "no room left" in last["error"] and met_office["years"] == [2000]

    def test_the_store_has_nothing_wrong_with_it(self, folder, met_office):
        keep(2000)
        found = data_store.check(root_of(folder))
        assert (found["pieces"], found["problems"], found["notes"]) == (2, 0, 0)

    def test_only_en4_has_zips(self):
        name = "0" * 32
        assert data_store.PIECE_NAME.match(f"en4/{name}.zip") and data_store.PIECE_NAME.match(f"en4/{name}.csv.gz")
        assert not data_store.PIECE_NAME.match(f"wod/{name}.zip") and not data_store.PIECE_NAME.match("en4/mine.zip")


class TestForm:
    def test_the_years_are_to_the_last_full_one_and_there_is_no_area(self):
        assert store_expand.years_of("temperature", "en4", None) == (1900, LAST)
        request, errors = store_expand.check(form(TEMPERATURE, start="2000", end="2001"), BUILTIN)
        assert not errors and request["years"] == [2000, 2001] and request["lon_lim"] is None
        assert store_expand.check(form(TEMPERATURE, start=str(LAST + 1)), BUILTIN)[1]["start"]

    def test_the_size_is_of_the_years_not_held_once_for_every_variable(self, folder, met_office):
        def size(*datasets):
            return store_expand.size_of(request_of(*datasets, years=(2000, 2001), lon=None, lat=None), held(folder), BUILTIN)

        assert size(TEMPERATURE, SALINITY) == size(TEMPERATURE) == {"bytes": 389_000_000, "unknown": []}
        keep(2000)
        assert size(TEMPERATURE)["bytes"] == 194_000_000


class TestMatchup:
    def test_a_year_held_is_read_and_left_as_it_is(self, folder, met_office):
        matchup(folder, None)
        without = rows()
        assert len(without) == 9 * 12 * 3
        keep(2000)
        before = files(folder)
        met_office["years"].clear()
        matchup(folder)
        pd.testing.assert_frame_equal(rows(), without)
        # thinned, and for another variable: each reads the zip again
        assert len(rows(thinning=en4.thinning_mod.check(None))) == 5 * 12 * 3
        assert len(rows("salinity")) == len(without)
        assert met_office["years"] == []
        en4.clear_kept()
        assert files(folder) == before

    def test_a_matchup_adds_nothing(self, folder, met_office, capsys):
        keep(2000)
        before = files(folder)
        met_office["years"].clear()
        matchup(folder)
        capsys.readouterr()
        rows(last=2001)
        assert met_office["years"] == [2001] and files(folder) == before
        # only what is downloaded is counted
        assert "about 0.2 GB for 2000-2001 (1 of the years are in your data store)" in capsys.readouterr().out

    def test_the_store_for_when_a_download_fails(self, folder, met_office):
        keep(2000)
        before = files(folder)
        met_office["years"].clear()
        matchup(folder, "fallback")
        fresh = rows()
        assert met_office["years"] == [2000]
        met_office["down"] = {2000, 2001}
        matchup(folder, "fallback")
        pd.testing.assert_frame_equal(rows(), fresh)
        assert files(folder) == before
        with pytest.raises(ConnectionError):
            rows(first=2001, last=2001)

    def test_with_no_store_it_is_downloaded(self, folder, met_office):
        keep(2000)
        met_office["years"].clear()
        matchup(folder, None)
        rows()
        assert met_office["years"] == [2000]

    def test_a_zip_that_cannot_be_read_is_not_removed(self, folder, met_office):
        keep(2000)
        path = next(x["path"] for x in held(folder) if x["variable"] == "profiles")
        with open(path, "wb") as handle:
            handle.write(b"not a zip")
        matchup(folder)
        with pytest.raises(zipfile.BadZipFile):
            rows()
        en4.clear_kept()
        assert os.path.isfile(path)

    def test_the_recipes_page_knows_the_years_held(self, folder, met_office, oceanvalrc):
        assert recipes_gui.en4_held() == []
        keep(2000)
        assert recipes_gui.en4_held() == [2000]
        oceanvalrc.write_text(json.dumps({"settings": {"data_store": str(folder), "data_store_use": "fallback"}}))
        assert recipes_gui.en4_held() == []


class TestWindow:
    @staticmethod
    def _rows(folder):
        reply = store_view.view(BUILTIN, {"data_store": str(folder)})
        return {x["name"]: x for x in reply["rows"] if x["recipe"] == "en4"}

    def test_how_much_is_held(self, folder, met_office, monkeypatch):
        assert {x["state"] for x in self._rows(folder).values()} == {"empty"}
        keep(2000, 2001)
        both = self._rows(folder)
        assert set(both) == {"temperature", "salinity"}
        for row in both.values():
            assert (row["state"], row["year"], row["periods"], row["mappable"]) == ("partial", "2000–2001", "2000–2001", True)
            assert row["missing"] == [f"Years not in the data store: 1900–1999, 2002–{LAST}."] and "thinned" in row["maps_of"]
        assert store_view.area(BUILTIN, {"data_store": str(folder)}, "salinity", "en4") == {
            "ok": True, "extent": "whole ocean", "areas": []}
        monkeypatch.setattr(store_view, "en4_years", lambda: [2000, 2001])
        assert {x["state"] for x in self._rows(folder).values()} == {"complete"}
        assert ("temperature", "en4") in store_view.complete(BUILTIN, {"data_store": str(folder)})

    def test_a_map_reads_only_the_years_asked_for(self, folder, met_office, tmp_path, monkeypatch):
        keep(2000, 2002)
        app = app_module.App(str(tmp_path))
        app.settings = {**app.settings, "data_store": str(folder)}
        app.view = "datastore"
        assert app.open_store("point")
        read, real = [], pd.read_csv
        monkeypatch.setattr(store_viewer, "_en4_points", lambda row, found, years, real=store_viewer._en4_points: (
            read.append(tuple(years)), real(row, found, years))[1])
        first = app.store_points({"key": "temperature/en4"})
        assert first["ok"], first
        assert list(first["years"]) == [2002, 2002] and first["all_years"] == [2000, 2001, 2002]
        more = app.store_points({"key": "temperature/en4", "years": "[2000, 2001]"})
        assert more["ok"] and more["all_years"] == [2000, 2001, 2002] and read == [(2002, 2002), (2000, 2001)]
        df = app._store_observations("salinity/en4", (2000, 2000))[2]
        assert set(df.year) == {2000} and df.observation.between(34, 36).all()
        # at most five in a cell in a month
        assert len(df[df.lon < 0].drop_duplicates(["lon", "month"])) == 5 * 12
        saved = app.store_points_save({
            "key": "temperature/en4", "years": [2001, 2001], "months": None, "lon": [-10, 0], "lat": [45, 55],
            "directory": str(tmp_path), "name": "mine"})
        assert saved["ok"] and set(real(tmp_path / "mine.csv").year) == {2001}
        assert matchup_map.years_of(df) == [2000]
        app.reset()

    def test_a_year_is_removed_with_both_of_its_files(self, folder, met_office):
        keep(2000, 2001)
        settings = {"data_store": str(folder)}
        (row,) = store_edit.held(BUILTIN, settings)["rows"]
        assert row["source"] == "EN4 profiles" and row["shared"] and row["held"] == "2000–2001" and row["what"] == "Years"
        assert [x["label"] for x in row["periods"]] == ["2000", "2001"] and all(len(x["ids"]) == 2 for x in row["periods"])
        before = files(folder)
        assert store_edit.remove(row["periods"][0]["ids"], settings)["removed"] == 2
        assert data_store.en4_years(held(folder)) == [2001]
        assert len(before) - len(files(folder)) == 2
