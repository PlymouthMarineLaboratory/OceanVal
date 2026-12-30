"""Expand: filling the data store on purpose (oceanval.store_expand), from the
View the observational datastore page.

The servers are stood in for by the fakes of test_data_store.py, so nothing is
downloaded. What is checked is that a request is fetched as a matchup would
fetch it (the store's own rules for areas, levels and what is held), and that
the page's form is checked as it should be.
"""

import datetime
import json
import os

import pytest
from test_app import leftover_dir  # noqa: F401 (autouse)
from test_data_store import (  # noqa: F401 - the fixtures
    FakeCopernicus,
    FakeErddap,
    FakeIcesApi,
    cobe_file,
    entries,
    ices_api,
    retired,
    server,
    woa_files,
)

from oceanval import app as app_module
from oceanval import data_store, store_expand, store_view

BUILTIN = app_module.BUILTIN_DATASETS
NITRATE = {"name": "nitrate", "recipe": "woa23"}
TEMPERATURE_WOA = {"name": "temperature", "recipe": "woa23"}
COBE2 = {"name": "temperature", "recipe": "cobe2"}
CORALTEMP = {"name": "temperature", "recipe": "coraltemp"}
OSTIA = {"name": "temperature", "recipe": "ostia"}
OCCCI = {"name": "chlorophyll", "recipe": "occci"}
NSBC = {"name": "nitrate", "recipe": "nsbc"}
GLODAP = {"name": "ph", "recipe": "glodap"}
ICES_TEMPERATURE = {"name": "temperature", "recipe": "ices"}
ICES_NITRATE = {"name": "nitrate", "recipe": "ices"}
THIS_YEAR = datetime.date.today().year


def form(*datasets, **boxes):
    """The Expand form, with a small area unless it is given another."""
    body = {"datasets": list(datasets), "lon_min": "3", "lon_max": "4", "lat_min": "54", "lat_max": "55"}
    body.update(boxes)
    return body


@pytest.fixture
def folder(tmp_path, oceanvalrc):
    """A data store folder saved in the settings, as the window has it."""
    path = tmp_path / "store"
    path.mkdir()
    oceanvalrc.write_text(json.dumps({"settings": {"data_store": str(path)}}))
    yield path
    data_store.start(None)


def root_of(folder):
    return data_store.root(str(folder))


def run(request, news=None, **more):
    """store_expand.run, told to the list news; the request is as check() made it."""
    news = [] if news is None else news
    request = dict(request, **more)
    done = store_expand.run(**request, progress=news.append)
    return done, news


def request_of(*datasets, years=None, lon=(3, 4), lat=(54, 55), levels=None):
    return {"datasets": list(datasets), "years": list(years) if years else None,
            "lon_lim": list(lon) if lon else None, "lat_lim": list(lat) if lat else None, "levels": levels}


def finals(news):
    """The last thing said of each item."""
    last = {}
    for each in news:
        if "item" in each:
            last[each["item"]] = each
    return last


# --------------------------------------------------------------------------
# the form


class TestCheck:
    def test_a_good_form_for_a_year_based_dataset(self):
        request, errors = store_expand.check(form(COBE2, start="2000", end="2001"), BUILTIN)
        assert errors == {}
        assert request == {"datasets": [COBE2], "years": [2000, 2001], "lon_lim": [3.0, 4.0], "lat_lim": [54.0, 55.0],
                           "levels": None}

    def test_a_form_with_the_datasets_alone_is_for_everything(self):
        for row in BUILTIN:
            if not store_expand.kept(row["recipe"]):
                continue
            dataset = {"name": row["name"], "recipe": row["recipe"]}
            request, errors = store_expand.check({"datasets": [dataset]}, BUILTIN)
            assert errors == {}, dataset
            assert request == {"datasets": [dataset], "years": None, "lon_lim": None, "lat_lim": None,
                               "levels": "all" if row["recipe"] == "woa23" else None}
            assert store_expand.describe(request, BUILTIN).endswith("; everything")
            assert store_expand.summary(request).startswith("Everything will be fetched")

    def test_everything_is_said_in_the_datasets_own_terms(self):
        def said(*datasets, **boxes):
            return store_expand.summary(store_expand.check(dict({"datasets": list(datasets)}, **boxes), BUILTIN)[0])

        assert said(COBE2) == f"Everything will be fetched: 1850–{THIS_YEAR - 1}, the whole globe."
        assert said(TEMPERATURE_WOA) == "Everything will be fetched: 1955–2022, the whole globe, all depths."
        assert said(ICES_NITRATE) == f"Everything will be fetched: 1900–{THIS_YEAR}, the whole globe."
        assert said(NSBC) == "Everything will be fetched: all of its area."
        assert said(GLODAP) == "Everything will be fetched."
        assert said(COBE2, NSBC) == "Everything will be fetched: every year, area and depth each dataset has."
        assert said(COBE2, start="2000") == "Only part will be fetched: from 2000."

    def test_the_water_column_is_kept_unless_the_surface_is_asked_for(self):
        assert store_expand.check(form(NITRATE), BUILTIN)[0]["levels"] == "all"
        assert store_expand.check(form(NITRATE, water_column="Yes"), BUILTIN)[0]["levels"] == "all"
        assert store_expand.check(form(NITRATE, water_column="no"), BUILTIN)[0]["levels"] == "top"
        # nothing else has levels to choose between
        assert store_expand.check(form(NSBC, water_column="no"), BUILTIN)[0]["levels"] is None

    @pytest.mark.parametrize("start,end,years", [
        ("2000", "2001", [2000, 2001]), ("2000", "", [2000, None]), ("", "2001", [None, 2001]), ("", "", None),
    ])
    def test_an_empty_year_is_no_limit(self, start, end, years):
        request, errors = store_expand.check(form(COBE2, start=start, end=end), BUILTIN)
        assert errors == {} and request["years"] == years

    @pytest.mark.parametrize("start,end,box", [
        ("abc", "2000", "start"), ("2000", "1999", "end"), (str(THIS_YEAR + 1), "", "start"),
        ("2000", str(THIS_YEAR + 1), "end"), ("2000.5", "2001", "start"),
    ])
    def test_the_years_given_must_be_whole_years_in_order_and_not_to_come(self, start, end, box):
        request, errors = store_expand.check(form(COBE2, start=start, end=end), BUILTIN)
        assert request is None and box in errors

    def test_years_none_of_the_datasets_has_are_refused(self):
        request, errors = store_expand.check(form(COBE2, end="1800"), BUILTIN)
        assert request is None and "1850" in errors["start"]
        assert "start" in store_expand.check(form(COBE2, TEMPERATURE_WOA, end="1800"), BUILTIN)[1]
        # another that has something to fetch goes on
        assert store_expand.check(form(COBE2, NSBC, end="1800"), BUILTIN)[1] == {}
        assert store_expand.check(form(COBE2, TEMPERATURE_WOA, end="1900"), BUILTIN)[1] == {}

    def test_an_empty_limit_of_the_area_is_the_globes(self):
        request, errors = store_expand.check({"datasets": [COBE2], "lat_min": "40"}, BUILTIN)
        assert errors == {} and (request["lon_lim"], request["lat_lim"]) == ([-180, 180], [40, 90])

    @pytest.mark.parametrize("boxes", [
        {"lon_min": "x"}, {"lon_min": "5", "lon_max": "4"},
        {"lat_min": "56", "lat_max": "55"}, {"lat_min": "-91"}, {"lat_max": "91"},
        {"lon_min": "-181"}, {"lon_max": "181"},
    ])
    def test_the_area_given_must_be_a_box_inside_the_globe(self, boxes):
        request, errors = store_expand.check(form(COBE2, **boxes), BUILTIN)
        assert request is None and errors

    def test_the_whole_globe_is_a_valid_area(self):
        request, errors = store_expand.check(
            form(COBE2, start="2000", end="2000", lon_min="-180", lon_max="180", lat_min="-90", lat_max="90"), BUILTIN)
        assert errors == {}

    def test_glodap_is_whole_so_it_needs_no_area_years_or_levels(self):
        request, errors = store_expand.check({"datasets": [GLODAP]}, BUILTIN)
        assert errors == {} and request["lon_lim"] is None and request["years"] is None and request["levels"] is None

    def test_a_dataset_must_be_chosen_and_be_a_built_in_one(self):
        assert "datasets" in store_expand.check(form(), BUILTIN)[1]
        assert "datasets" in store_expand.check(form({"name": "nitrate", "recipe": "nope"}), BUILTIN)[1]
        assert "datasets" in store_expand.check({"datasets": "everything"}, BUILTIN)[1]
        assert "datasets" in store_expand.check({"datasets": [5, None, "x"]}, BUILTIN)[1]
        # picked twice is picked once
        request, _ = store_expand.check(form(NSBC, NSBC), BUILTIN)
        assert request["datasets"] == [NSBC]

    def test_a_request_is_described_in_a_line(self):
        request, _ = store_expand.check(form(COBE2, OCCCI, NSBC, start="2000", end="2001"), BUILTIN)
        text = store_expand.describe(request, BUILTIN)
        assert "Sea water temperature (COBE-SST 2)" in text and "and 1 more" in text
        assert "2000–2001" in text and "lon 3 to 4, lat 54 to 55" in text
        request, _ = store_expand.check(form(NITRATE, water_column="no"), BUILTIN)
        assert "the surface only" in store_expand.describe(request, BUILTIN)


# --------------------------------------------------------------------------
# what is fetched, by the store's own rules


class TestRun:
    def test_woa23_is_kept_cut_to_the_area_and_said_so(self, folder, server):
        done, news = run(request_of(NITRATE, levels="top"))
        assert done
        kept = entries(root_of(folder))
        assert len(kept) == 12 and len(server.opened) == 12
        assert {tuple(x["box"]) for x in kept} == {(3, 4, 54, 55)}
        assert {x["levels"] for x in kept} == {"top"}
        # told first what there is to do, then each file as it goes
        assert news[0]["kind"] == "expand"
        assert news[0]["items"] == [{"key": "nitrate/woa23", "label": "Nitrate concentration in sea water (World Ocean Atlas 2023)",
                                     "total": 12}]
        last = finals(news)["nitrate/woa23"]
        assert (last["status"], last["done"], last["total"], last["saved"], last["held"]) == ("done", 12, 12, 12, 0)
        assert [x["done"] for x in news if x.get("status") == "working"][-1] == 12

    def test_what_is_held_is_not_fetched_again(self, folder, server):
        run(request_of(NITRATE, levels="top"))
        server.opened.clear()
        done, news = run(request_of(NITRATE, levels="top"))
        assert done and server.opened == []
        last = finals(news)["nitrate/woa23"]
        assert (last["saved"], last["held"]) == (0, 12)

    def test_a_smaller_area_is_taken_from_what_is_held(self, folder, server):
        run(request_of(NITRATE, levels="top", lon=(0, 8), lat=(50, 58)))
        server.opened.clear()
        run(request_of(NITRATE, levels="top"))
        assert server.opened == []

    def test_a_wider_area_widens_the_pieces_to_cover_both(self, folder, server):
        root = root_of(folder)
        run(request_of(NITRATE, levels="top"))
        run(request_of(NITRATE, levels="top", lon=(5, 6), lat=(54, 55)))
        kept = entries(root)
        assert len(kept) == 12
        # as a matchup does it: the piece covers what was held and what is asked for now
        assert {tuple(x["box"]) for x in kept} == {(3, 6, 54, 55)}
        assert len(retired(root)) == 12

    def test_the_water_column_replaces_the_surface_but_not_the_other_way(self, folder, server):
        root = root_of(folder)
        run(request_of(NITRATE, levels="top"))
        run(request_of(NITRATE, levels="all"))
        assert {x["levels"] for x in entries(root)} == {"all"}
        server.opened.clear()
        done, news = run(request_of(NITRATE, levels="top"))
        assert done and server.opened == [] and {x["levels"] for x in entries(root)} == {"all"}
        assert finals(news)["nitrate/woa23"]["held"] == 12

    def test_cobe2_is_kept_a_year_at_a_time(self, folder, server):
        root = root_of(folder)
        done, news = run(request_of(COBE2, years=(2000, 2000)))
        assert done
        assert [x["year"] for x in entries(root)] == [2000]
        assert finals(news)["temperature/cobe2"]["total"] == 1
        server.opened.clear()
        server.downloaded.clear()
        # one more year only
        done, news = run(request_of(COBE2, years=(2000, 2001)))
        assert sorted(x["year"] for x in entries(root)) == [2000, 2001]
        last = finals(news)["temperature/cobe2"]
        assert (last["saved"], last["held"], last["total"]) == (1, 1, 2)
        # a year the file does not have all of is not kept, as a matchup does not keep it
        done, news = run(request_of(COBE2, years=(2002, 2002)))
        assert sorted(x["year"] for x in entries(root)) == [2000, 2001]

    def test_coraltemp_is_asked_of_erddap_a_year_at_a_time(self, folder, monkeypatch, tmp_path):
        fake = FakeErddap(str(tmp_path))
        monkeypatch.setattr(data_store.erddap, "fetch", fake.fetch)
        monkeypatch.setattr(data_store.erddap, "years", fake.years)
        root = root_of(folder)
        assert store_expand.needs_years("temperature", "coraltemp")
        done, news = run(request_of(CORALTEMP, years=(2000, 2001)))
        assert done
        # one at a time, each kept before the next is asked for
        assert fake.asked == [("coraltemp", [2000], [3, 4, 54, 55]), ("coraltemp", [2001], [3, 4, 54, 55])]
        assert sorted(x["year"] for x in entries(root)) == [2000, 2001]
        assert finals(news)["temperature/coraltemp"]["total"] == 2

    def test_ostia_is_asked_of_copernicus_marine_a_year_at_a_time(self, folder, monkeypatch, tmp_path):
        fake = FakeCopernicus(str(tmp_path))
        monkeypatch.setattr(data_store.cmems, "fetch", fake.fetch)
        monkeypatch.setattr(data_store.cmems, "years", fake.years)
        root = root_of(folder)
        assert store_expand.needs_years("temperature", "ostia")
        done, news = run(request_of(OSTIA, years=(2000, 2001)))
        assert done
        assert fake.asked == [("ostia", [2000], [3, 4, 54, 55]), ("ostia", [2001], [3, 4, 54, 55])]
        assert sorted(x["year"] for x in entries(root)) == [2000, 2001]
        assert finals(news)["temperature/ostia"]["total"] == 2

    def test_a_server_that_does_not_answer_is_reported_and_what_is_held_stays(self, folder, server):
        root = root_of(folder)
        run(request_of(COBE2, years=(2000, 2000)))
        server.down = True
        server.download_down = True
        done, news = run(request_of(COBE2, years=(2000, 2001)))
        assert not done
        last = finals(news)["temperature/cobe2"]
        assert last["status"] == "failed" and last["error"]
        assert [x["year"] for x in entries(root)] == [2000]

    def test_ices_is_fetched_once_for_every_variable_from_it(self, folder, ices_api):
        root = root_of(folder)
        done, news = run(request_of(ICES_TEMPERATURE, ICES_NITRATE, years=(2000, 2001)))
        assert done
        # temperature is from CTD and ICE, nitrate from ICE: ICE is asked of once
        asked = sorted(x[0] for x in ices_api.asked)
        assert asked == ["CTD", "ICE"]
        assert sorted((x["dataset"], x["year"]) for x in entries(root)) == [
            ("CTD", 2000), ("CTD", 2001), ("ICE", 2000), ("ICE", 2001)]
        # the box is whole degrees, as a matchup's
        assert {tuple(x["box"]) for x in entries(root)} == {(3, 4, 54, 55)}
        assert {"ices/CTD", "ices/ICE"} == set(finals(news))
        assert all(x["status"] == "done" and x["done"] == 2 for x in finals(news).values())

    def test_ices_years_held_are_not_asked_for_again(self, folder, ices_api):
        run(request_of(ICES_NITRATE, years=(2000, 2001)))
        ices_api.asked.clear()
        done, news = run(request_of(ICES_NITRATE, years=(2000, 2002)))
        assert done
        assert [x[:3] for x in ices_api.asked] == [("ICE", "2002", "2002")]
        last = finals(news)["ices/ICE"]
        # the year ICES has nothing for is kept as a year with no data: neither downloaded data nor held
        assert (last["done"], last["total"], last["saved"], last["held"]) == (3, 3, 0, 2)
        assert sorted((x["year"], x["rows"]) for x in entries(root_of(folder)))[-1] == (2002, 0)

    def test_ices_not_answering_is_reported(self, folder, ices_api):
        ices_api.down = True
        done, news = run(request_of(ICES_NITRATE, years=(2000, 2001)))
        assert not done and finals(news)["ices/ICE"]["status"] == "failed"
        # nothing was got, so nothing is kept
        assert not os.path.exists(os.path.join(root_of(folder), data_store.INDEX)) or entries(root_of(folder)) == []

    def test_the_store_is_used_whatever_the_matchups_use_it_for(self, folder, server, oceanvalrc):
        # in the fallback mode a matchup downloads each time; filling the store does not
        oceanvalrc.write_text(json.dumps({"settings": {"data_store": str(folder), "data_store_use": "fallback"}}))
        run(request_of(NITRATE, levels="top"))
        server.opened.clear()
        done, news = run(request_of(NITRATE, levels="top"))
        assert server.opened == [] and finals(news)["nitrate/woa23"]["held"] == 12

    def test_without_a_store_it_says_so(self, oceanvalrc):
        oceanvalrc.write_text("{}")
        with pytest.raises(ValueError, match="no data store"):
            run(request_of(NITRATE, levels="top"))

    def test_the_store_that_is_filled_is_found_by_the_page(self, folder, server):
        run(request_of(NITRATE, levels="top"))
        view = store_view.view(BUILTIN, {"data_store": str(folder)})
        row = next(x for x in view["rows"] if (x["name"], x["recipe"]) == ("nitrate", "woa23"))
        assert row["downloaded"] and row["water_column"] == "Surface only"
        assert row["year"] == "12 files"
        extent = store_view.area(BUILTIN, {"data_store": str(folder)}, "nitrate", "woa23")["extent"]
        assert extent.startswith("lon 3") and "lat 5" in extent


class TestEverything:
    """A request with no limits fetches all there is of a dataset."""

    def test_every_dataset_is_complete_after_it(self, folder, monkeypatch):
        # each file and year the store is asked for is taken as fetched: what is left out would leave it partial
        got = []

        def gridded(comparison, files, thredds, box, levels, years=None, **more):
            box = data_store.within_domain(list(box), comparison["builtin"]) if thredds else list(data_store.GLOBAL)
            for url in [files] if isinstance(files, str) else files:
                for year in years or [None]:
                    got.append(dict(kind="gridded", dataset=comparison["builtin"], variable=comparison["obs_variable"],
                                    url=url, year=year, levels=levels, box=box, path=None))
            return {"saved": 1, "held": 0, "failed": 0}

        monkeypatch.setattr(data_store, "gridded", gridded)
        checked = 0
        for row in BUILTIN:
            if row["point"] or not store_expand.kept(row["recipe"]):
                continue
            del got[:]
            request, _ = store_expand.check({"datasets": [{"name": row["name"], "recipe": row["recipe"]}]}, BUILTIN)
            assert run(request)[0]
            assert store_view._stored(row, got, extent=False)[4], (row["name"], row["recipe"])
            checked += 1
        assert checked > 10

    @pytest.mark.parametrize("recipe", ["ices", "wod"])
    def test_the_point_data_kept_by_year_are_asked_for_from_1900_to_now(self, folder, monkeypatch, recipe):
        made = []

        def fetched(names, first, last, lon, lat, *args, **more):
            made.append((first, last, tuple(lon), tuple(lat)))
            return {name: {"saved": 1, "held": 0, "empty": 0, "failed": 0} for name in names}

        monkeypatch.setattr(data_store, recipe, fetched)
        done, news = run(request_of({"name": "nitrate", "recipe": recipe}, lon=None, lat=None))
        assert done and made == [(1900, THIS_YEAR, (-180, 180), (-90, 90))]
        assert all(x["total"] == THIS_YEAR - 1899 for x in finals(news).values())

    def test_one_held_in_part_is_widened_and_deepened(self, folder, server):
        root = root_of(folder)
        run(request_of(NITRATE, levels="top"))
        request, _ = store_expand.check({"datasets": [NITRATE]}, BUILTIN)
        done, news = run(request)
        assert done and finals(news)["nitrate/woa23"]["saved"] == 12
        kept = entries(root)
        assert len(kept) == 12
        assert {(tuple(x["box"]), x["levels"]) for x in kept} == {(tuple(data_store.GLOBAL), "all")}
        assert store_view.complete(BUILTIN, {"data_store": str(folder)}) >= {("nitrate", "woa23")}

    def test_a_dataset_without_the_years_does_not_stop_the_others(self, folder, server):
        done, news = run(request_of(TEMPERATURE_WOA, COBE2, years=(None, 1900)))
        last = finals(news)
        assert not done and last["temperature/woa23"]["status"] == "failed" and "1955" in last["temperature/woa23"]["error"]
        assert last["temperature/cobe2"]["status"] == "done" and last["temperature/cobe2"]["total"] == 51

    def test_the_years_done_are_kept_when_a_later_one_fails(self, folder, monkeypatch, tmp_path):
        fake = FakeErddap(str(tmp_path))

        def fetch(dataset, wanted, box):
            fake.down = 2001 in wanted
            return fake.fetch(dataset, wanted, box)

        monkeypatch.setattr(data_store.erddap, "fetch", fetch)
        monkeypatch.setattr(data_store.erddap, "years", lambda dataset: [2000, 2001, 2002])
        done, news = run(request_of(CORALTEMP, years=(2000, 2002)))
        assert not done and finals(news)["temperature/coraltemp"]["status"] == "failed"
        assert [x["year"] for x in entries(root_of(folder))] == [2000]


class TestWorldOceanDatabase:
    """Its years are saved a few at a time, and a server that is down is not asked for them all."""

    WOD = {"name": "nitrate", "recipe": "wod"}

    def rows(self):
        import pandas as pd

        return pd.DataFrame({"lon": [3.5], "lat": [54.5], "year": [2000], "month": [1], "day": [1], "depth": [0.0],
                             "observation": [1.0]})

    def test_each_group_of_years_is_kept_before_the_next(self, folder, monkeypatch):
        from oceanval import wod

        held = []

        def download(wanted):
            index = os.path.join(root_of(folder), data_store.INDEX)
            held.append((sorted({x[1] for x in wanted}), len(entries(root_of(folder))) if os.path.exists(index) else 0))
            return [{year: self.rows() for year in range(a, b + 1)} for _, a, b, _ in wanted]

        monkeypatch.setattr(wod, "download_years", download)
        done, news = run(request_of(self.WOD, {"name": "phosphate", "recipe": "wod"}, years=(2000, 2006)))
        assert done and held == [([2000, 2001, 2002, 2003, 2004], 0), ([2005, 2006], 10)]
        assert len(entries(root_of(folder))) == 14 and finals(news)["wod"]["saved"] == 14

    def test_a_server_that_is_down_is_not_asked_for_every_year(self, folder, monkeypatch):
        from oceanval import wod

        asked = []

        def download(wanted):
            asked.append(wanted)
            return [{x[1]: ConnectionError("timed out")} for x in wanted]

        monkeypatch.setattr(wod, "download_years", download)
        done, news = run(request_of(self.WOD))
        assert not done and len(asked) == 1
        last = finals(news)["wod"]
        assert last["status"] == "failed" and last["done"] == last["total"]


class TestSize:
    def size(self, *datasets, held=(), **boxes):
        request, errors = store_expand.check(dict({"datasets": list(datasets)}, **boxes), BUILTIN)
        assert errors == {}
        return store_expand.size_of(request, list(held), BUILTIN)

    def test_woa23_is_near_what_it_was_in_a_store(self):
        # 12 files of 11.19 MB
        assert self.size(NITRATE)["bytes"] == pytest.approx(12 * 11.19e6, rel=0.05)
        assert self.size(NITRATE, water_column="no")["bytes"] == pytest.approx(12 * 0.26e6, rel=0.05)
        # half the globe is half of it, and every decade seven times
        assert self.size(NITRATE, lat_min="0")["bytes"] == pytest.approx(6 * 11.19e6, rel=0.05)
        assert self.size(TEMPERATURE_WOA)["bytes"] == pytest.approx(7 * self.size(TEMPERATURE_WOA, start="2020")["bytes"], rel=0.01)

    def test_the_large_ones_are_tens_of_gigabytes(self):
        for dataset in (CORALTEMP, OSTIA, OCCCI):
            assert 15e9 < self.size(dataset)["bytes"] < 100e9
        assert self.size(COBE2)["bytes"] < 1e9

    def test_what_is_held_is_left_out_and_what_must_be_widened_is_not(self):
        # (without a size of their own in the index, the pieces do not change the estimate)
        everything = self.size(NITRATE)["bytes"]
        whole = pieces_of(NITRATE)
        assert self.size(NITRATE, held=whole[:6])["bytes"] == pytest.approx(everything / 2, rel=0.01)
        assert self.size(NITRATE, held=whole) == {"bytes": 0, "unknown": []}
        assert self.size(NITRATE, held=pieces_of(NITRATE, levels="top"))["bytes"] == everything
        assert self.size(NITRATE, held=pieces_of(NITRATE, box=[0, 10, 50, 60]))["bytes"] == everything
        # the pieces held say how large the others are
        half = [dict(x, bytes=5_000_000) for x in whole[:6]]
        assert self.size(NITRATE, held=half)["bytes"] == pytest.approx(30e6, rel=0.01)

    def test_a_size_that_is_not_known_is_said_so(self):
        size = self.size(ICES_NITRATE)
        assert size["bytes"] == 0 and len(size["unknown"]) == 1
        assert store_expand.size_said(size, None) == ("The size is not known until it is downloaded.", False)
        both, _ = store_expand.size_said(self.size(ICES_NITRATE, NITRATE), 70e9)
        assert both.startswith("About 134 MB to download, and Nitrate") and "70 GB free" in both

    def test_only_what_clearly_cannot_fit_is_too_much(self):
        size = {"bytes": int(50e9), "unknown": []}
        assert store_expand.size_said(size, 70e9) == ("About 50 GB to download; 70 GB free on the data store's disk.", False)
        line, too_much = store_expand.size_said(size, 40e9)
        assert "It may not fit." in line and not too_much
        assert store_expand.size_said(size, 10e9)[1]
        assert store_expand.size_said({"bytes": 0, "unknown": []}, 0) == ("The data store has all of this already.", False)

    def test_every_dataset_can_be_sized(self):
        for row in BUILTIN:
            if store_expand.kept(row["recipe"]):
                size = self.size({"name": row["name"], "recipe": row["recipe"]})
                assert size["bytes"] > 0 or size["unknown"], row["recipe"]


class TestWhatIsCalled:
    """The calls to the store for datasets there is no stand-in server for."""

    @pytest.fixture
    def calls(self, folder, monkeypatch):
        made = []

        def gridded(comparison, files, thredds, box, levels, years=None, label=None, store_only=False, on_piece=None):
            made.append(dict(comparison=comparison, files=files, thredds=thredds, box=box, levels=levels, years=years,
                             store_only=store_only))
            return {"saved": 0, "held": 1, "failed": 0}

        monkeypatch.setattr(data_store, "gridded", gridded)
        return made

    def test_nothing_is_opened_or_read_back(self, calls):
        run(request_of(NSBC))
        assert calls and all(x["store_only"] for x in calls)

    def test_woa23_temperature_is_a_call_for_each_decade_the_years_touch(self, calls):
        done, news = run(request_of(TEMPERATURE_WOA, years=(1990, 2010), levels="top"))
        assert done
        assert len(calls) == 3
        assert {x["levels"] for x in calls} == {"top"}
        urls = [x["files"] if isinstance(x["files"], str) else x["files"][0] for x in calls]
        assert len({u for u in urls}) == 3
        assert all(x["comparison"]["builtin"] == "woa23" for x in calls)

    def test_years_outside_every_decade_fail_that_dataset_only(self, calls):
        done, news = run(request_of(TEMPERATURE_WOA, NITRATE, years=(1800, 1850), levels="top"))
        assert not done
        last = finals(news)
        assert last["temperature/woa23"]["status"] == "failed" and "1955" in last["temperature/woa23"]["error"]
        assert last["nitrate/woa23"]["status"] == "done"

    def test_occci_files_are_those_of_the_years(self, calls):
        done, news = run(request_of(OCCCI, years=(2000, 2001)))
        assert done
        files = calls[0]["files"]
        assert files and all(("2000" in f or "2001" in f) for f in files)
        assert calls[0]["years"] is None

    def test_cobe2_is_given_its_years(self, calls):
        run(request_of(COBE2, years=(2000, 2002)))
        assert calls[0]["years"] == [2000, 2001, 2002]

    def test_glodap_is_asked_for_the_whole_globe(self, calls):
        done, news = run(request_of(GLODAP, years=None, lon=None, lat=None))
        assert done and tuple(calls[0]["box"]) == tuple(data_store.GLOBAL)

    def test_a_nsbc_is_asked_for_the_area_with_no_levels_to_choose(self, calls):
        run(request_of(NSBC))
        assert tuple(calls[0]["box"]) == (3, 4, 54, 55) and calls[0]["levels"] == "all"

    def test_one_dataset_failing_does_not_stop_the_next(self, folder, monkeypatch):
        made = []

        def gridded(comparison, files, thredds, box, levels, years=None, label=None, store_only=False, on_piece=None):
            made.append(comparison["builtin"])
            if comparison["builtin"] == "nsbc":
                raise ConnectionError("Connection timed out")
            return {"saved": 1, "held": 0, "failed": 0}

        monkeypatch.setattr(data_store, "gridded", gridded)
        done, news = run(request_of(NSBC, GLODAP, lon=(3, 4), lat=(54, 55)))
        assert not done and "nsbc" in made and "glodap" in made
        last = finals(news)
        assert last["nitrate/nsbc"]["status"] == "failed" and "ConnectionError" in last["nitrate/nsbc"]["error"]
        assert last["ph/glodap"]["status"] == "done"

    def test_files_that_could_not_be_downloaded_are_a_failure_not_a_success(self, folder, monkeypatch):
        monkeypatch.setattr(data_store, "gridded", lambda *a, **k: {"saved": 0, "held": 1, "failed": 2})
        done, news = run(request_of(NSBC))
        assert not done and "2 could not be downloaded" in finals(news)["nitrate/nsbc"]["error"]


class TestTheStoreKeywords:
    """store_only and on_piece change nothing for a matchup."""

    def test_without_them_the_dataset_is_returned(self, folder, server):
        from test_data_store import WOA_URLS, MODEL_BOX, woa_comparison

        data_store.start({"folder": str(folder), "root": root_of(folder), "use": "always"})
        told = []
        ds = data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top", on_piece=lambda *a: told.append(a))
        assert ds is not None and not isinstance(ds, dict)
        assert [s for _, s in told] == ["saved"] * 12
        counts = data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top", store_only=True)
        assert counts == {"saved": 0, "held": 12, "failed": 0}

    def test_a_callback_that_raises_does_not_stop_the_work(self, folder, server):
        from test_data_store import WOA_URLS, MODEL_BOX, woa_comparison

        def boom(*args):
            raise RuntimeError("no")

        data_store.start({"folder": str(folder), "root": root_of(folder), "use": "always"})
        counts = data_store.gridded(woa_comparison(), WOA_URLS, True, MODEL_BOX, "top", store_only=True, on_piece=boom)
        assert counts["saved"] == 12


# --------------------------------------------------------------------------
# what the store holds all of: Complete, not Expand, and All years


def row_of(dataset):
    return next(x for x in BUILTIN if (x["name"], x["recipe"]) == (dataset["name"], dataset["recipe"]))


def pieces_of(dataset, box=None, levels="all", years=None, urls=None):
    """The index's pieces of a dataset as the store keeps them: a piece for each of
    its files (urls, every one by default), or each of years for one kept a year at a time."""
    recipe = dataset["recipe"]
    box = list(data_store.GLOBAL) if box is None else box
    if recipe in ("glodapv3", "hansell"):
        return [dict(kind=recipe, dataset=recipe, variable=dataset["name"], year=None, box=box, rows=5, url="u", path=None)]
    if recipe == "ices":
        return [dict(kind="ices", dataset=code, variable=None, year=year, box=box, rows=5, url=None, path=None)
                for code in store_view._recipe(dataset["name"], "ices")[1] for year in years]
    variable = store_view._recipe(dataset["name"], recipe)[0]
    if years is not None:
        units = [("u", year) for year in years]
    else:
        units = [(url, None) for url in (store_view._urls(dataset["name"], recipe)[0] if urls is None else urls)]
    return [dict(kind="gridded", dataset=recipe, variable=variable, url=url, year=year, levels=levels, box=box, path=None)
            for url, year in units]


def state(dataset, pieces):
    """What the page is told of a dataset: (years_complete, complete)."""
    return store_view._stored(row_of(dataset), pieces, extent=False)[3:]


class TestComplete:
    def test_woa23_held_for_the_globe_and_the_water_column_is_complete(self):
        assert state(NITRATE, pieces_of(NITRATE)) == ("All months", True)
        # the surface alone, or a part of the globe, is not
        assert state(NITRATE, pieces_of(NITRATE, levels="top")) == ("All months", False)
        assert state(NITRATE, pieces_of(NITRATE, box=[-10, 5, 45, 60])) == ("All months", False)
        # nor is it without one of its months
        assert state(NITRATE, pieces_of(NITRATE)[:-1]) == (None, False)
        # a box of most of the globe is kept as the whole of it
        assert data_store.snap((-179.5, 179.5), (-89.5, 89.5)) == data_store.GLOBAL

    def test_woa23_temperature_needs_every_decade(self):
        everything = pieces_of(TEMPERATURE_WOA)
        assert len(everything) == 12 * 7
        assert state(TEMPERATURE_WOA, everything) == ("All decades", True)
        assert state(TEMPERATURE_WOA, everything[12:]) == (None, False)

    def test_a_dataset_kept_by_year_needs_every_year_to_last_year(self, monkeypatch):
        assert store_view._last_full_year() == THIS_YEAR - 1
        monkeypatch.setattr(store_view, "_last_full_year", lambda: 1855)
        assert state(COBE2, pieces_of(COBE2, years=range(1850, 1856))) == ("All years", True)
        # last year is wanted: a dataset that runs to the present is not complete once a year is added to it
        assert state(COBE2, pieces_of(COBE2, years=range(1850, 1855))) == (None, False)
        assert state(COBE2, pieces_of(COBE2, years=[1850, 1851, 1853, 1854, 1855])) == (None, False)
        # every year, of a model's area only: the years are all there, the area is not
        assert state(COBE2, pieces_of(COBE2, years=range(1850, 1856), box=[-10, 5, 45, 60])) == ("All years", False)
        # a year a piece of the whole globe, another of an area, is not complete either
        mixed = pieces_of(COBE2, years=range(1850, 1855)) + pieces_of(COBE2, years=[1855], box=[0, 1, 0, 1])
        assert state(COBE2, mixed) == ("All years", False)

    def test_oisst_is_complete_from_1982(self, monkeypatch):
        # 1981 has only September to December, and a year without 12 months is never kept
        oisst = {"name": "temperature", "recipe": "oisst"}
        monkeypatch.setattr(store_view, "_last_full_year", lambda: 1984)
        assert state(oisst, pieces_of(oisst, years=range(1982, 1985))) == ("All years", True)

    def test_occci_needs_every_file(self):
        everything = pieces_of(OCCCI)
        assert state(OCCCI, everything) == ("All years", True)
        assert state(OCCCI, everything[:-12]) == (None, False)

    def test_nsbc_is_complete_for_its_own_area(self):
        assert state(NSBC, pieces_of(NSBC, box=list(data_store.DOMAINS["nsbc"]))) == ("All years", True)
        assert state(NSBC, pieces_of(NSBC, box=[-16, 16, 47, 66])) == ("All years", True)
        assert state(NSBC, pieces_of(NSBC, box=[-15, 15, 48, 60])) == ("All years", False)

    def test_a_dataset_kept_whole_is_complete_once_held(self):
        socat = {"name": "pco2", "recipe": "socat"}
        assert state(socat, pieces_of(socat)) == ("All years", True)
        assert state(GLODAP, pieces_of(GLODAP)) == ("All years", True)
        for dataset in ({"name": "alkalinity", "recipe": "glodapv3"}, {"name": "doc", "recipe": "hansell"}):
            assert state(dataset, pieces_of(dataset)) == ("All years", True)

    def test_ices_is_never_complete(self):
        # its years keep gaining observations
        assert "ices" in store_view.LIVE
        everything = pieces_of(ICES_TEMPERATURE, years=range(1900, THIS_YEAR + 1))
        assert state(ICES_TEMPERATURE, everything) == (None, False)

    def test_what_is_not_held_is_not_complete(self):
        for row in BUILTIN:
            assert store_view._stored(row, [], extent=False)[3:] == (None, False)

    def test_the_view_and_complete_say_it_of_a_store(self, folder):
        root = data_store.prepare(str(folder))
        for piece in pieces_of(NITRATE) + pieces_of(COBE2, years=[2000]):
            entry = {key: piece[key] for key in ("kind", "dataset", "variable", "url", "year", "levels", "box")}
            # the file is not read for this (the extent of one that cannot be read is said so)
            assert data_store._save(root, entry, lambda path: open(path, "wb").close(), ".nc", lambda old: False)
        settings = {"data_store": str(folder)}
        assert store_view.complete(BUILTIN, settings) == {("nitrate", "woa23")}
        rows = {(x["name"], x["recipe"]): x for x in store_view.view(BUILTIN, settings)["rows"]}
        assert rows["nitrate", "woa23"]["complete"] and rows["nitrate", "woa23"]["years_complete"] == "All months"
        cobe = rows["temperature", "cobe2"]
        assert cobe["downloaded"] and not cobe["complete"] and cobe["years_complete"] is None
        assert store_view.complete(BUILTIN, {}) == set()


# --------------------------------------------------------------------------
# the window: jobs in the background, one at a time

from test_app import post, wait_for  # noqa: E402
from oceanval.app import App  # noqa: E402


@pytest.fixture
def started(monkeypatch):
    """The processes the app would start, recorded and not started, and the ones it is asked to stop."""
    made, stopped = [], []

    def start(run):
        made.append(run)

    monkeypatch.setattr(app_module.Run, "start", start)
    monkeypatch.setattr(app_module.Run, "stop", lambda run: stopped.append(run))
    return made, stopped


@pytest.fixture
def window(tmp_path, folder):
    app = App(cwd=str(tmp_path))
    app.start()
    yield app
    app.close()


def asked(app, *datasets, **boxes):
    return post(app, "/api/store_expand", {"form": form(*datasets, **boxes)})


def statuses(app):
    return [(x["id"], x["status"]) for x in app.state()["store_expand"]["jobs"]]


def finish(app, job, code=0):
    job["run"].returncode = code
    app._store_expand_finished(job, job["run"])


class TestJobs:
    def test_the_routes_need_the_token(self, window):
        for route in ("/api/store_expand", "/api/store_expand_size", "/api/store_expand_cancel", "/api/store_expand_clear"):
            assert post(window, route, {}, token="wrong")[0] == 403

    def test_a_form_that_is_wrong_starts_nothing(self, window, started):
        status, reply = asked(window, NSBC, lon_min="x")
        assert status == 200 and not reply["ok"] and "lon_min" in reply["errors"]
        status, reply = post(window, "/api/store_expand", {"form": "nonsense"})
        assert not reply["ok"] and "datasets" in reply["errors"]
        assert started[0] == [] and statuses(window) == []

    def test_a_dataset_the_store_holds_all_of_is_not_asked_for(self, window, started):
        made, _ = started
        TestStored.fill_complete(window)
        status, reply = asked(window, NSBC)
        assert status == 200 and not reply["ok"] and "holds all of this" in reply["errors"]["general"]
        assert made == [] and statuses(window) == []
        # with another that is not complete, it is
        status, reply = asked(window, NSBC, GLODAP)
        assert reply["ok"] and len(made) == 1

    def test_the_size_is_said_and_what_cannot_fit_is_refused(self, window, started, monkeypatch):
        made, _ = started
        status, reply = post(window, "/api/store_expand_size", {"form": {"datasets": [NITRATE]}})
        assert status == 200 and reply["ok"] and not reply["too_much"]
        assert reply["size"].startswith("About 134 MB to download; ") and "Everything" in reply["summary"]
        assert not post(window, "/api/store_expand_size", {"form": {"datasets": []}})[1]["ok"]
        usage = app_module.shutil.disk_usage("/")
        monkeypatch.setattr(app_module.shutil, "disk_usage", lambda path: usage._replace(free=int(1e9)))
        status, reply = post(window, "/api/store_expand", {"form": {"datasets": [CORALTEMP]}})
        assert not reply["ok"] and "not enough room" in reply["errors"]["general"] and made == []
        # a part that fits is not
        assert asked(window, CORALTEMP)[1]["ok"] and len(made) == 1

    def test_without_a_store_nothing_is_started(self, tmp_path, oceanvalrc, started):
        oceanvalrc.write_text("{}")
        app = App(cwd=str(tmp_path))
        app.start()
        try:
            status, reply = asked(app, NSBC)
            assert not reply["ok"] and "no data store" in reply["errors"]["general"].lower()
            assert started[0] == []
        finally:
            app.close()

    def test_a_job_is_a_process_of_its_own_and_the_next_waits(self, window, started):
        made, _ = started
        assert asked(window, NSBC)[1] == {"ok": True}
        assert asked(window, GLODAP)[1] == {"ok": True}
        # one at a time
        assert len(made) == 1 and made[0].args[0] == "expand"
        assert json.loads(made[0].args[1])["datasets"] == [NSBC]
        assert statuses(window) == [(1, "working"), (2, "queued")]
        first = window._store_jobs[0]
        assert "Nitrate concentration in sea water (North Sea Biogeochemical Climatology)" in first["summary"]
        # busy, so closing the browser does not kill it
        assert window._busy()
        finish(window, first)
        assert len(made) == 2 and statuses(window)[0][1] in ("done", "failed") and statuses(window)[1] == (2, "working")
        finish(window, window._store_jobs[1])
        assert not window._busy()

    def test_news_is_kept_item_by_item_and_the_end_is_what_was_done(self, window, started):
        asked(window, NSBC, GLODAP)
        job = window._store_jobs[0]
        window._store_expand_news(job, {"kind": "expand", "items": [
            {"key": "nitrate/nsbc", "label": "Nitrate (NSBC)", "total": 1},
            {"key": "ph/glodap", "label": "pH (GLODAP)", "total": 1}]})
        window._store_expand_news(job, {"kind": "expand", "item": "nitrate/nsbc", "status": "working", "total": 1,
                                        "done": 0, "saved": 0, "held": 0})
        items = window.state()["store_expand"]["jobs"][0]["items"]
        assert [x["status"] for x in items] == ["working", "todo"]
        window._store_expand_news(job, {"kind": "expand", "item": "nitrate/nsbc", "status": "done", "total": 1,
                                        "done": 1, "saved": 1, "held": 0})
        window._store_expand_news(job, {"kind": "expand", "item": "ph/glodap", "status": "failed", "total": 1,
                                        "done": 0, "saved": 0, "held": 0, "error": "ConnectionError: down"})
        # news of other kinds, or nonsense, is not taken
        window._store_expand_news(job, {"kind": "matchups"})
        window._store_expand_news(job, "nonsense")
        finish(window, job)
        done = window.state()["store_expand"]["jobs"][0]
        assert done["status"] == "failed"
        assert [(x["key"], x["status"], x["error"]) for x in done["items"]] == [
            ("nitrate/nsbc", "done", None), ("ph/glodap", "failed", "ConnectionError: down")]

    def test_every_item_done_is_a_job_done(self, window, started):
        asked(window, NSBC)
        job = window._store_jobs[0]
        window._store_expand_news(job, {"kind": "expand", "items": [{"key": "nitrate/nsbc", "label": "x", "total": 1}]})
        window._store_expand_news(job, {"kind": "expand", "item": "nitrate/nsbc", "status": "done", "total": 1,
                                        "done": 1, "saved": 1, "held": 0})
        finish(window, job)
        assert statuses(window) == [(1, "done")]

    def test_a_process_that_died_is_a_failed_job_with_its_last_words(self, window, started):
        asked(window, NSBC)
        job = window._store_jobs[0]
        job["tail"].write("Traceback (most recent call last):\nValueError: There is no data store: set a folder\n")
        finish(window, job, code=1)
        done = window.state()["store_expand"]["jobs"][0]
        assert done["status"] == "failed" and "ValueError" in done["error"]

    def test_stop_ends_a_working_job_and_takes_a_waiting_one_out_of_the_queue(self, window, started):
        made, stopped = started
        asked(window, NSBC)
        asked(window, GLODAP)
        assert post(window, "/api/store_expand_cancel", {"id": 2})[1] == {"ok": True}
        assert statuses(window) == [(1, "working"), (2, "stopped")]
        assert stopped == []
        post(window, "/api/store_expand_cancel", {"id": 1})
        assert statuses(window) == [(1, "stopped"), (2, "stopped")] and stopped == [made[0]]
        # the process ending afterwards changes nothing, and nothing waiting is started
        finish(window, window._store_jobs[0], code=-15)
        assert statuses(window) == [(1, "stopped"), (2, "stopped")] and len(made) == 1
        assert not window._busy()

    def test_news_of_a_stopped_job_is_ignored(self, window, started):
        asked(window, NSBC)
        job = window._store_jobs[0]
        post(window, "/api/store_expand_cancel", {"id": 1})
        window._store_expand_news(job, {"kind": "expand", "items": [{"key": "a", "label": "a", "total": 1}]})
        assert window.state()["store_expand"]["jobs"][0]["items"] == []

    def test_clear_forgets_what_has_ended_and_never_what_is_going(self, window, started):
        asked(window, NSBC)
        asked(window, GLODAP)
        finish(window, window._store_jobs[0])
        assert post(window, "/api/store_expand_clear", {"id": 2})[1] == {"ok": True}
        assert statuses(window) == [(1, "done")] or statuses(window)[0][0] == 1
        post(window, "/api/store_expand_clear", {})
        assert [s for _, s in statuses(window)] == ["working"]

    def test_restart_stops_every_job_and_forgets_them(self, window, started):
        made, stopped = started
        asked(window, NSBC)
        asked(window, GLODAP)
        window.reset()
        assert statuses(window) == [] and stopped == [made[0]]
        assert not window._busy()

    def test_quitting_stops_the_job(self, tmp_path, folder, started):
        made, stopped = started
        app = App(cwd=str(tmp_path))
        app.start()
        asked(app, NSBC)
        app.close()
        assert stopped == [made[0]]

    def test_the_child_runs_a_request_and_tells_the_window(self, folder, server, capfd):
        from oceanval import app_child

        request = request_of(NITRATE, levels="top")
        app_child.main(["expand", json.dumps(request)])
        out = capfd.readouterr().out
        # (the marker's first character is a line break to str.splitlines)
        lines = [json.loads(x.split("oceanval-progress ", 1)[1]) for x in out.splitlines()
                 if x.startswith("oceanval-progress ")]
        assert lines[0]["items"][0]["key"] == "nitrate/woa23"
        assert lines[-1]["status"] == "done" and lines[-1]["saved"] == 12
        assert len(entries(root_of(folder))) == 12

    def test_a_request_that_cannot_be_read_exits_with_an_error(self, folder):
        from oceanval import app_child

        with pytest.raises(BaseException):
            app_child.main(["expand", "{ not json"])


# --------------------------------------------------------------------------
# the page


def _open_page(browser, app, width=1400):
    """The page of the data store, with its two tiles, once the store has been looked at."""
    url = app.start()
    page = browser.new_page(viewport={"width": width, "height": 1100})
    page.goto(url)
    page.click("#home-datastore")
    page.wait_for_selector("#view-datastore:not([hidden])")
    page.wait_for_function("() => !document.querySelector('#store-where .identify__spinner')")
    return page


def _dataset(page, name, recipe, kind="gridded"):
    """That dataset's own page, from the one with the tiles or from another dataset's: where what is held of it is said."""
    if page.is_visible("#view-datastore"):
        page.click(f"#store-{kind}")
    prefix = {"gridded": "mg", "point": "mp"}[kind]
    page.wait_for_function(f"() => document.getElementById('{prefix}-variable').options.length > 0")
    page.select_option(f"#{prefix}-variable", name)
    page.select_option(f"#{prefix}-source", recipe)
    held = page.locator(f"#{prefix}-held")
    # (its place for the dataset's own job is there once what is held is said)
    held.locator(f'[data-own-job="{name}/{recipe}"]').wait_for(state="attached")
    return held


def _pick(page, text):
    page.locator("#sx-list tr", has_text=text).first.click()


class TestPage:
    def test_the_button_for_several_and_each_datasets_own(self, browser, window, started):
        page = _open_page(browser, window)
        assert page.text_content("#store-expand-open").strip() == "Add to the datastore"
        # (the tiles are what the page is for)
        assert "btn--ghost" in page.get_attribute("#store-expand-open", "class")
        assert page.is_enabled("#store-expand-open") and page.is_hidden("#store-expand-spin")
        button = _dataset(page, "nitrate", "woa23").locator(".btn")
        assert button.text_content().strip() == "Expand" and "btn--primary" in button.get_attribute("class")

    def test_what_is_wrong_is_said_in_bold_red(self, browser, window, started):
        page = _open_page(browser, window)
        page.click("#store-expand-open")
        _pick(page, "COBE-SST 2")
        page.click("#sx-part")
        page.fill("#sx-start", str(THIS_YEAR + 5))
        page.click("#sx-start-job")
        page.wait_for_function("document.getElementById('sx-msg-years').textContent === 'The first year cannot be in the future.'")
        for box in ("sx-msg-datasets", "sx-msg-years", "sx-msg-area", "sx-msg"):
            look = page.evaluate("(id) => { const s = getComputedStyle(document.getElementById(id)); return [s.color, s.fontWeight]; }", box)
            assert look == ["rgb(192, 57, 43)", "700"], box

    def test_the_form_asks_for_nothing_but_the_datasets(self, browser, window, started):
        page = _open_page(browser, window)
        page.click("#store-expand-open")
        page.wait_for_selector("#store-expand:not([hidden])")
        assert page.is_disabled("#sx-start-job") and page.is_hidden("#sx-part")
        assert page.locator("#sx-list tr.is-picked").count() == 0
        _pick(page, "COBE-SST 2")
        assert page.is_enabled("#sx-start-job") and page.is_hidden("#sx-options")
        # what will be fetched, and roughly how much
        page.wait_for_function("document.getElementById('sx-what').textContent.includes('Everything will be fetched: 1850')")
        assert "to download" in page.inner_text("#sx-size") and "free" in page.inner_text("#sx-size")
        # the limits are there for who wants them, and only those that make a difference
        page.click("#sx-part")
        assert page.is_visible("#sx-row-years") and page.is_visible("#sx-row-area") and page.is_hidden("#sx-row-water")
        assert page.locator("#sx-options .own-req").count() == 0 and page.locator("#sx-options .is-needed").count() == 0
        _pick(page, "World Ocean Atlas 2023")
        assert page.is_visible("#sx-row-water") and page.is_checked("#sx-water-yes")
        # and the one that is picked can be taken out again
        page.locator("#sx-list tr.is-picked").first.click()
        assert page.locator("#sx-list tr.is-picked").count() == 1
        # nothing is a tick box
        assert page.locator("#store-expand input[type=checkbox]").count() == 0

    @pytest.mark.parametrize("dataset,kind", [
        (COBE2, "gridded"), (CORALTEMP, "gridded"), (OCCCI, "gridded"), (TEMPERATURE_WOA, "gridded"), (NITRATE, "gridded"),
        (NSBC, "gridded"), (GLODAP, "gridded"), (ICES_NITRATE, "point"), ({"name": "nitrate", "recipe": "wod"}, "point"),
    ], ids=lambda x: x if isinstance(x, str) else f"{x['name']}-{x['recipe']}")
    def test_expand_then_add_is_for_everything(self, browser, window, started, monkeypatch, dataset, kind):
        # (whatever the room on the disk the tests run on)
        monkeypatch.setattr(app_module.shutil, "disk_usage", lambda path: type("U", (), {"free": int(1e12)}))
        page = _open_page(browser, window)
        _dataset(page, dataset["name"], dataset["recipe"], kind).locator(".btn").click()
        page.click("#sx-start-job")
        page.wait_for_selector("#store-expand", state="hidden")
        assert json.loads(started[0][0].args[1]) == request_of(
            dataset, lon=None, lat=None, levels="all" if dataset["recipe"] == "woa23" else None)

    def test_one_held_in_part_is_not_asked_for_only_what_is_held(self, browser, window, started):
        TestStored.fill(window)
        page = _open_page(browser, window)
        _dataset(page, "nitrate", "nsbc").locator(".btn").click()
        page.click("#sx-start-job")
        page.wait_for_selector("#store-expand", state="hidden")
        assert json.loads(started[0][0].args[1]) == request_of(NSBC, lon=None, lat=None)

    def test_closing_the_limits_goes_back_to_everything(self, browser, window, started):
        page = _open_page(browser, window)
        _dataset(page, "nitrate", "woa23").locator(".btn").click()
        page.click("#sx-part")
        page.fill("#sx-lat_min", "40")
        page.check("#sx-water-no")
        page.wait_for_function("document.getElementById('sx-what').textContent.includes('Only part')")
        assert "the surface only" in page.inner_text("#sx-what")
        page.click("#sx-part")
        page.wait_for_function("document.getElementById('sx-what').textContent.includes('Everything')")
        page.click("#sx-start-job")
        page.wait_for_selector("#store-expand", state="hidden")
        assert json.loads(started[0][0].args[1]) == request_of(NITRATE, lon=None, lat=None, levels="all")

    def test_what_cannot_fit_is_said_beside_the_button(self, browser, window, started, monkeypatch):
        monkeypatch.setattr(app_module.shutil, "disk_usage", lambda path: type("U", (), {"free": int(1e9)}))
        page = _open_page(browser, window)
        _dataset(page, "temperature", "coraltemp").locator(".btn").click()
        page.click("#sx-start-job")
        page.wait_for_function("document.getElementById('sx-msg').textContent.includes('not enough room')")
        assert page.is_visible("#store-expand") and page.is_visible("#sx-msg") and page.is_hidden("#sx-size")
        assert started[0] == []
        # what was asked for is still said, though Add was pressed before it was worked out
        page.wait_for_function("document.getElementById('sx-what').textContent.includes('Everything will be fetched: 1985')")

    @pytest.mark.parametrize("status,counts,said", [
        ("done", (12, 12, 0), "Added: 12 downloaded, 0 in the store already"),
        ("done", (12, 0, 12), "Everything asked for was already in the data store"),
        ("done", (12, 0, 0), "there is no data for what was asked for"),
        ("failed", (3, 3, 0), "the server did not answer"),
    ])
    def test_a_datasets_own_page_says_how_its_job_ended(self, browser, window, started, status, counts, said):
        page = _open_page(browser, window)
        _dataset(page, "nitrate", "nsbc").locator(".btn").click()
        page.click("#sx-start-job")
        page.wait_for_selector('#mg-held .store__job[data-status="working"]')
        assert page.is_hidden("#mg-held [data-adding]")
        job = window._store_jobs[0]
        done, saved, held = counts
        window._store_expand_news(job, {"kind": "expand", "items": [{"key": "nitrate/nsbc", "label": "Nitrate (NSBC)", "total": 12}]})
        window._store_expand_news(job, {"kind": "expand", "item": "nitrate/nsbc", "status": status, "total": 12, "done": done,
                                        "saved": saved, "held": held, "error": said if status == "failed" else None})
        finish(window, job)
        page.wait_for_selector(f'#mg-held .store__job[data-status="{status}"]')
        page.wait_for_function("text => document.getElementById('mg-held').textContent.includes(text)", arg=said)
        # another dataset's page does not say it
        page.select_option("#mg-source", "woa23")
        page.wait_for_function("() => document.querySelector('#mg-held [data-own-job]').dataset.ownJob === 'nitrate/woa23'")
        assert page.locator("#mg-held .store__job").count() == 0

    def test_the_search_narrows_the_list(self, browser, window, started):
        page = _open_page(browser, window)
        page.click("#store-expand-open")
        everything = page.locator("#sx-list tr").count()
        page.fill("#sx-search", "glodap")
        assert 0 < page.locator("#sx-list tr").count() < everything
        page.fill("#sx-search", "zzzz")
        assert "No dataset matches" in page.inner_text("#sx-list")

    def test_a_form_that_is_wrong_says_where_and_stays_open(self, browser, window, started):
        made, _ = started
        page = _open_page(browser, window)
        page.click("#store-expand-open")
        _pick(page, "COBE-SST 2")
        page.click("#sx-part")
        page.fill("#sx-start", "abc")
        page.fill("#sx-lat_min", "95")
        page.click("#sx-start-job")
        page.wait_for_function("document.getElementById('sx-msg-years').textContent !== ''")
        assert page.text_content("#sx-msg-area")
        assert not page.is_hidden("#store-expand") and made == []
        # editing a box takes its message away
        page.fill("#sx-start", "2000")
        assert page.text_content("#sx-msg-years") == ""

    def test_asking_closes_the_form_and_a_circle_turns_while_it_goes(self, browser, window, started):
        made, _ = started
        page = _open_page(browser, window)
        page.click("#store-expand-open")
        _pick(page, "COBE-SST 2")
        page.click("#sx-part")
        page.fill("#sx-start", "2000")
        page.fill("#sx-end", "2001")
        for name, value in (("lon_min", "3"), ("lon_max", "4"), ("lat_min", "54"), ("lat_max", "55")):
            page.fill(f"#sx-{name}", value)
        page.click("#sx-start-job")
        page.wait_for_selector("#store-expand", state="hidden")
        page.wait_for_selector("#store-jobs .store__job")
        assert page.is_visible("#store-expand-spin")
        assert json.loads(made[0].args[1]) == request_of(COBE2, years=(2000, 2001), lon=(3, 4), lat=(54, 55))
        # the user can go on: the form is empty and another can be asked for at once
        page.click("#store-expand-open")
        assert page.locator("#sx-list tr.is-picked").count() == 0 and page.input_value("#sx-start") == ""
        _pick(page, "GLODAP")
        page.click("#sx-start-job")
        page.wait_for_selector("#store-expand", state="hidden")
        page.wait_for_function("document.querySelectorAll('#store-jobs .store__job').length === 2")
        assert [x.get_attribute("data-status") for x in page.locator("#store-jobs .store__job").all()] == ["working", "queued"]
        assert len(made) == 1

    def test_the_page_follows_the_job_and_refreshes_when_it_ends(self, browser, window, started):
        page = _open_page(browser, window)
        counted = lambda: page.inner_text("#store-gridded .choice__text")
        assert "partial" not in counted()
        asked(window, NSBC)
        page.wait_for_selector("#store-jobs .store__job")
        job = window._store_jobs[0]
        window._store_expand_news(job, {"kind": "expand", "items": [{"key": "nitrate/nsbc", "label": "Nitrate (NSBC)", "total": 4}]})
        window._store_expand_news(job, {"kind": "expand", "item": "nitrate/nsbc", "status": "working", "total": 4,
                                        "done": 1, "saved": 1, "held": 0})
        page.wait_for_function("document.querySelector('#store-jobs').textContent.includes('1 of 4')")
        assert page.is_visible("#store-expand-spin")
        # what it adds is counted when it is done
        TestStored.fill(window)
        window._store_expand_news(job, {"kind": "expand", "item": "nitrate/nsbc", "status": "done", "total": 4,
                                        "done": 4, "saved": 4, "held": 0})
        finish(window, job)
        page.wait_for_function("document.querySelector('#store-jobs').textContent.includes('Added')")
        page.wait_for_selector("#store-expand-spin", state="hidden")
        page.wait_for_function("document.querySelector('#store-gridded .choice__text').textContent.includes('1 partial')")
        # Clear takes the line away
        page.click("#store-jobs .store__job .btn")
        page.wait_for_selector("#store-jobs-wrap", state="hidden")

    def test_stop_in_the_page_stops_the_job(self, browser, window, started):
        made, stopped = started
        page = _open_page(browser, window)
        asked(window, NSBC)
        page.wait_for_selector("#store-jobs .store__job")
        assert page.text_content("#store-jobs .store__job .btn").strip() == "Stop"
        page.click("#store-jobs .store__job .btn")
        page.wait_for_selector('#store-jobs .store__job[data-status="stopped"]')
        assert stopped == [made[0]]
        page.wait_for_selector("#store-expand-spin", state="hidden")

    def test_a_datasets_page_expands_that_dataset_alone(self, browser, window, started):
        made, _ = started
        page = _open_page(browser, window)
        held = _dataset(page, "nitrate", "nsbc")
        assert "Not downloaded" in held.inner_text() and "Covers" in held.inner_text()
        held.locator(".btn").click()
        page.wait_for_selector("#store-expand:not([hidden])")
        assert "Nitrate concentration in sea water (North Sea Biogeochemical Climatology)" in page.text_content("#store-expand-title")
        # no list to pick from, and only the boxes this dataset makes a difference to
        page.click("#sx-part")
        assert page.is_hidden("#sx-block-datasets") and page.is_visible("#sx-row-area")
        assert page.is_hidden("#sx-row-years") and page.is_hidden("#sx-row-water")
        assert "Nothing of this dataset is in the data store yet" in page.inner_text("#sx-held")
        assert page.is_enabled("#sx-start-job")
        for name, value in (("lon_min", "3"), ("lon_max", "4"), ("lat_min", "54"), ("lat_max", "55")):
            page.fill(f"#sx-{name}", value)
        page.click("#sx-start-job")
        page.wait_for_selector("#store-expand", state="hidden")
        # the page says it is being added, and so does the one with the tiles
        page.wait_for_selector("#mg-held .store__job")
        page.click("#back-open")
        page.wait_for_selector("#store-jobs .store__job")
        assert json.loads(made[0].args[1])["datasets"] == [NSBC]

    def test_a_dataset_of_woa23_asks_about_the_water_column_and_years_for_decades(self, browser, window, started):
        page = _open_page(browser, window)
        _dataset(page, "temperature", "woa23").locator(".btn").click()
        page.wait_for_selector("#store-expand:not([hidden])")
        page.click("#sx-part")
        assert page.is_visible("#sx-row-years") and page.is_visible("#sx-row-water")
        assert "decades" in page.inner_text("#sx-years-note")
        # the other WOA23 ones are one climatology each
        page.click("#sx-close")
        _dataset(page, "nitrate", "woa23").locator(".btn").click()
        page.click("#sx-part")
        assert page.is_hidden("#sx-row-years") and page.is_visible("#sx-row-water")

    def test_the_form_says_what_is_held_and_escape_closes_it(self, browser, window, started):
        TestStored.fill(window)
        page = _open_page(browser, window)
        _dataset(page, "nitrate", "nsbc").locator(".btn").click()
        page.wait_for_selector("#store-expand:not([hidden])")
        assert "In the data store now" in page.inner_text("#sx-held")
        page.keyboard.press("Escape")
        page.wait_for_selector("#store-expand", state="hidden")
        # the page behind is usable again
        assert page.evaluate("document.getElementById('store-expand-open').closest('[inert]') === null")

    def test_a_dataset_the_store_holds_all_of_shows_complete(self, browser, window, started):
        TestStored.fill_complete(window)
        page = _open_page(browser, window)
        held = _dataset(page, "nitrate", "nsbc")
        # Complete, which is read and not pressed, with nothing to expand
        assert held.locator(".group__line.is-ok").text_content().strip() == "Complete"
        assert held.locator(".btn").count() == 0 and "all years" in held.inner_text().lower()
        page.click("#back-open")
        page.wait_for_selector("#view-datastore:not([hidden])")
        page.wait_for_function("() => !document.getElementById('store-expand-open').disabled")
        # it cannot be picked to be expanded
        page.click("#store-expand-open")
        page.wait_for_selector("#store-expand:not([hidden])")
        page.fill("#sx-search", "North Sea nitrate")
        listed = page.locator("#sx-list tr", has_text="North Sea Biogeochemical")
        assert listed.locator(".sx__tag.is-complete").text_content() == "complete"
        assert listed.locator("button").is_disabled()
        listed.click()
        assert page.locator("#sx-list tr.is-picked").count() == 0 and page.is_disabled("#sx-start-job")

    def test_a_dataset_held_in_part_still_has_expand(self, browser, window, started):
        TestStored.fill(window)
        page = _open_page(browser, window)
        held = _dataset(page, "nitrate", "nsbc")
        assert held.locator(".btn").text_content() == "Expand" and "Partial" in held.inner_text()
        assert held.locator(".group__line.is-ok").count() == 0

    def test_without_a_store_nothing_can_be_expanded(self, browser, tmp_path, oceanvalrc, started):
        oceanvalrc.write_text("{}")
        app = App(cwd=str(tmp_path))
        try:
            page = _open_page(browser, app)
            assert page.is_disabled("#store-expand-open")
            assert "No data store is set" in page.inner_text("#store-where")
            assert page.is_disabled("#store-gridded") and page.is_disabled("#store-point")
            # but the folder can be given, and Back comes here again
            page.click("#store-preferences")
            page.wait_for_selector("#view-preferences:not([hidden])")
            page.click("#back-open")
            page.wait_for_selector("#view-datastore:not([hidden])")
        finally:
            app.close()


class TestStored:
    @staticmethod
    def fill_complete(app):
        """All of NSBC nitrate in the store the app was given: its one file, of all its area (a real, small file)."""
        import numpy as np
        import xarray as xr

        root = data_store.prepare(app.settings["data_store"])
        lon, lat = np.arange(-15.0, 15.25, 0.25), np.arange(48.0, 65.25, 0.25)
        variable = store_view._recipe("nitrate", "nsbc")[0]

        def write(path):
            xr.Dataset({variable: (("lat", "lon"), np.zeros((len(lat), len(lon))))},
                       coords={"lon": lon, "lat": lat}).to_netcdf(path)

        url = store_view._urls("nitrate", "nsbc")[0][0]
        assert data_store._save(
            root, dict(kind="gridded", dataset="nsbc", url=url, variable=variable, year=None, levels="all",
                       box=list(data_store.DOMAINS["nsbc"])),
            write, ".nc", lambda old: False)
        return root

    @staticmethod
    def fill(app):
        """NSBC nitrate in the store the app was given (a real, small file), as the job would leave it."""
        import numpy as np
        import xarray as xr

        folder = app.settings["data_store"]
        root = data_store.prepare(folder)
        lon, lat = np.arange(3.0, 5.0), np.arange(54.0, 56.0)

        def write(path):
            xr.Dataset({"no3": (("lat", "lon"), np.zeros((2, 2)))}, coords={"lon": lon, "lat": lat}).to_netcdf(path)

        variable = store_view._recipe("nitrate", "nsbc")[0]
        assert data_store._save(
            root, dict(kind="gridded", dataset="nsbc", url="u", variable=variable, year=None, levels="all", box=[3, 4, 54, 55]),
            write, ".nc", lambda old: False)
        return root
