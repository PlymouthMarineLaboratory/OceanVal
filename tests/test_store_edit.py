"""Edit the datastore: what is listed of a data store, the window's routes, and the dialog in a browser (skipped where
Chromium is not installed). What is deleted, and what never is, is tests/test_data_store.py's TestRemove."""

import json
import os

import pytest
import store_files as made
from test_app import leftover_dir, post  # noqa: F401 (leftover_dir is autouse)
from test_matchup_viewer_browser import _toast  # noqa: F401
from test_store_expand import finish, started  # noqa: F401
from test_store_viewer_browser import _window

from oceanval import data_store, store_edit, store_view
from oceanval.app import BUILTIN_DATASETS, App


def small(root, year=None, **entry):
    """Keep a piece whose file is ten bytes (it is not read for the listing)."""
    entry = dict(dict(kind="gridded", url="u", year=year, levels="all", box=list(data_store.GLOBAL)), **entry)
    rows = entry.get("rows", 1)

    def write(path):
        with open(path, "wb") as handle:
            handle.write(b"x" * 10)

    kept = data_store._save(root, entry, write if rows else None, ".nc" if entry["kind"] == "gridded" else ".csv.gz", lambda old: False)
    assert kept
    return kept["id"]


@pytest.fixture
def folder(tmp_path):
    made_in = tmp_path / "store"
    made_in.mkdir()
    return made_in


@pytest.fixture
def root(folder):
    return data_store.prepare(str(folder))


def listed(folder):
    reply = store_edit.held(BUILTIN_DATASETS, {"data_store": str(folder)})
    assert reply["ok"]
    return {row["key"]: row for row in reply["rows"]}


class TestListing:
    def test_what_is_held_and_nothing_else(self, folder):
        made.fill(folder)
        rows = listed(folder)
        temperature = store_view._recipe("temperature", "woa23")[0]
        nitrate = store_view._recipe("nitrate", "woa23")[0]
        assert set(rows) == {
            "gridded/cobe2/sst", f"gridded/woa23/{nitrate}", f"gridded/woa23/{temperature}",
            f"gridded/nsbc/{store_view._recipe('nitrate', 'nsbc')[0]}", "ices/CTD", "glodapv3/glodapv3/nitrate", "nsbs/nsbs/macrobenthos",
        }
        cobe = rows["gridded/cobe2/sst"]
        assert cobe["what"] == "Years" and [p["label"] for p in cobe["periods"]] == ["2000", "2001", "2002"]
        assert cobe["held"] == "2000–2002" and cobe["bytes"] == sum(p["bytes"] for p in cobe["periods"]) > 0
        assert sorted(cobe["ids"]) == sorted(x for p in cobe["periods"] for x in p["ids"])
        decades = rows[f"gridded/woa23/{temperature}"]
        assert decades["what"] == "Decades" and [(p["label"], len(p["ids"])) for p in decades["periods"]] == [("1995–2004", 12), ("2005–2014", 12)]
        # a climatology's months, and what is one file, go as a whole
        for key in (f"gridded/woa23/{nitrate}", "glodapv3/glodapv3/nitrate"):
            assert rows[key]["what"] is None and rows[key]["periods"] == []

    def test_ices_is_listed_by_the_download_that_serves_several_variables(self, folder, root):
        for year, rows in ((1999, 5), (2000, 0), (2002, 5)):
            small(root, year, kind="ices", dataset="CTD", rows=rows)
        small(root, 2002, kind="ices", dataset="ICE", rows=5)
        rows = listed(folder)
        ctd = rows["ices/CTD"]
        assert ctd["shared"] and "temperature" in ctd["variable"].lower() and "salinity" in ctd["variable"].lower()
        assert ctd["source"] == "ICES CTD data" and ctd["held"] == "1999–2000, 2002"
        assert [p["empty"] for p in ctd["periods"]] == [False, True, False]
        assert "nitrate" in rows["ices/ICE"]["variable"].lower() and rows["ices/ICE"]["what"] is None

    def test_occci_is_by_year_though_its_files_are_months(self, folder, root):
        name = next(x["name"] for x in BUILTIN_DATASETS if x["recipe"] == "occci")
        years = store_view.periods(name, "occci")[1][:2]
        for _, units in years:
            for url, _ in units:
                small(root, dataset="occci", variable=store_view._recipe(name, "occci")[0], url=url)
        row, = listed(folder).values()
        assert [(p["label"], len(p["ids"])) for p in row["periods"]] == [(str(year), len(units)) for year, units in years]

    def test_a_piece_of_no_dataset_there_is_now_can_go_too(self, folder, root):
        own = small(root, dataset="woa23", variable="old_an", url="gone")
        row, = listed(folder).values()
        assert row["ids"] == [own] and row["variable"] == "old_an" and row["periods"] == []

    def test_the_land_mask_goes_with_the_last_of_the_sea_ice(self, folder, root):
        ice = [small(root, year, dataset="oisst", variable=store_edit._sea_ice()) for year in (2000, 2001)]
        small(root, dataset="oisst", variable="lsmask")
        small(root, 2000, dataset="oisst", variable="sst")
        settings = {"data_store": str(folder)}
        assert set(listed(folder)) == {f"gridded/oisst/{store_edit._sea_ice()}", "gridded/oisst/sst"}
        assert store_edit.remove(ice[:1], settings)["removed"] == 1
        assert store_edit.remove(ice[1:], settings)["removed"] == 2
        assert set(listed(folder)) == {"gridded/oisst/sst"}

    def test_nothing_is_listed_or_removed_without_a_store(self, folder):
        assert store_edit.held(BUILTIN_DATASETS, {})["rows"] == []
        for settings in ({}, {"data_store": str(folder)}):
            with pytest.raises(ValueError):
                store_edit.remove(["a"], settings)
        assert os.listdir(folder) == []


class TestRoutes:
    @pytest.fixture
    def window(self, tmp_path, folder, root):
        self.id = small(root, 2000, dataset="cobe2", variable="sst")
        with open(os.environ["OCEANVALRC"], "w") as file:
            json.dump({"settings": {"data_store": str(folder)}}, file)
        app = App(cwd=str(tmp_path))
        app.start()
        yield app
        app.close()

    def test_the_token_is_needed(self, window, folder):
        for route in ("/api/store_edit", "/api/store_remove"):
            assert post(window, route, {"ids": [self.id]}, token="wrong")[0] == 403
        assert len(listed(folder)) == 1

    def test_a_folder_or_path_in_the_request_is_ignored(self, window, folder, tmp_path):
        mine = tmp_path / "mine.nc"
        mine.write_text("mine")
        for payload in ({"ids": [str(mine)], "root": str(tmp_path)}, {"ids": str(mine)}, {"ids": None}, {}):
            post(window, "/api/store_remove", payload)
        assert mine.exists() and len(listed(folder)) == 1

    def test_not_while_something_is_going(self, window, folder, started):  # noqa: F811
        form = {"datasets": [{"name": "nitrate", "recipe": "nsbc"}]}
        assert post(window, "/api/store_expand", {"form": form})[1]["ok"]
        reply = post(window, "/api/store_remove", {"ids": [self.id]})[1]
        assert not reply["ok"] and "going" in reply["error"] and len(listed(folder)) == 1
        # nor as one that was stopped is still ending
        job = window._store_jobs[0]
        window.store_expand_cancel(job["id"])
        assert not post(window, "/api/store_remove", {"ids": [self.id]})[1]["ok"]
        finish(window, job)
        window.status = "running"
        assert not post(window, "/api/store_remove", {"ids": [self.id]})[1]["ok"]
        window.status = "done"
        reply = post(window, "/api/store_remove", {"ids": [self.id]})[1]
        assert reply == {"ok": True, "removed": 1, "bytes": 10, "left": []} and listed(folder) == {}


class TestDialog:
    @pytest.fixture
    def page(self, browser, folder, tmp_path):
        made.fill(folder)
        tab, app, problems = _window(browser, folder, tmp_path)
        try:
            yield tab, app
            assert problems == []
        finally:
            tab.close()
            app.close()

    @staticmethod
    def open(tab):
        tab.click("#store-edit-open")
        tab.wait_for_selector("#se-list tr[data-key]")

    def test_a_year_is_removed_and_the_others_stay(self, page, folder):
        tab, _ = page
        # below Add to the datastore (where they are laid out: a button under the mouse grows)
        above, below = (tab.evaluate(f"[{x}.offsetLeft, {x}.offsetTop]") for x in (
            "document.getElementById('store-expand-open')", "document.getElementById('store-edit-open')"))
        assert below[0] == above[0] and below[1] > above[1] + 30
        self.open(tab)
        assert tab.locator("#se-list tr[data-key]").count() == 7 and tab.is_disabled("#se-remove")
        cobe = tab.locator('#se-list tr[data-key="gridded/cobe2/sst"]')
        cobe.locator(".btn").click()
        tab.locator(".se__grid .tick-label", has_text="2001").click()
        assert cobe.locator("input").evaluate("box => box.indeterminate")
        tab.click("#se-remove")
        # asked first, with the button that does nothing in hand
        assert "2001," in tab.inner_text("#se-going") and "cannot be undone" in tab.inner_text("#se-warning")
        assert tab.evaluate("document.activeElement.id") == "se-close"
        tab.click("#se-close")
        assert tab.is_visible("#se-choose") and len(listed(folder)["gridded/cobe2/sst"]["periods"]) == 3
        tab.click("#se-remove")
        tab.click("#se-remove")
        tab.wait_for_function("() => document.querySelector('#se-list tr[data-key=\"gridded/cobe2/sst\"]')?.innerText.includes('2000, 2002')")
        assert [p["label"] for p in listed(folder)["gridded/cobe2/sst"]["periods"]] == ["2000", "2002"]
        assert len(listed(folder)) == 7

    def test_a_run_of_years_and_a_whole_dataset(self, page, folder):
        tab, _ = page
        before = tab.inner_text("#store-gridded .choice__text")
        self.open(tab)
        cobe = tab.locator('#se-list tr[data-key="gridded/cobe2/sst"]')
        cobe.locator(".btn").click()
        boxes = tab.locator(".se__grid input")
        boxes.nth(0).click()
        boxes.nth(2).click(modifiers=["Shift"])
        assert cobe.locator("input").is_checked() and boxes.nth(1).is_checked()
        tab.fill("#se-search", "nsbc")
        assert tab.locator("#se-list tr[data-key]").count() == 1
        tab.locator("#se-list tr[data-key]").click()
        # what the search hides is still chosen, and is said before anything goes
        assert tab.inner_text("#se-what").startswith("2 datasets chosen")
        tab.click("#se-remove")
        assert tab.locator("#se-going li").count() == 2
        tab.click("#se-remove")
        tab.wait_for_function("() => !document.getElementById('se-remove').textContent.includes('for good')")
        tab.wait_for_function(f"() => document.querySelector('#store-gridded .choice__text').textContent !== {json.dumps(before)}")
        assert not {"gridded/cobe2/sst"} & set(listed(folder)) and len(listed(folder)) == 5
        # and it can be added again
        tab.click("#se-close")
        assert tab.is_hidden("#store-edit")
        tab.click("#store-expand-open")
        row = tab.locator("#sx-list tr", has_text="COBE-SST 2").first
        assert "in the store" not in row.inner_text()

    def test_with_everything_gone_it_closes_and_cannot_be_opened(self, page, folder):
        tab, _ = page
        self.open(tab)
        for i in range(7):
            tab.locator("#se-list tr[data-key]").nth(i).click()
        tab.click("#se-remove")
        tab.click("#se-remove")
        tab.wait_for_selector("#store-edit", state="hidden")
        tab.wait_for_selector("#store-edit-open[disabled]")
        assert listed(folder) == {}

    def test_a_refusal_is_said_and_escape_goes_back(self, page, folder):
        tab, app = page
        self.open(tab)
        tab.locator("#se-list tr[data-key]").first.click()
        tab.click("#se-remove")
        tab.keyboard.press("Escape")
        assert tab.is_visible("#store-edit") and tab.is_hidden("#se-confirm")
        tab.click("#se-remove")
        app._busy = lambda: True
        tab.click("#se-remove")
        tab.wait_for_selector("#se-what.is-error")
        assert "Nothing was removed" in tab.inner_text("#se-what") and len(listed(folder)) == 7
        tab.keyboard.press("Escape")
        assert tab.is_hidden("#store-edit")
