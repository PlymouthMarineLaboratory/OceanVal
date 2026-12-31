"""What matchup says of a run, in the oceanval window: why a matchup was not made, and the grid file used."""

import textwrap
import time

import pytest
from test_app import leftover_dir  # noqa: F401 (autouse)
from test_grid_beside import AT, grid, observations, output

from oceanval.app import App


def wait_for(condition, seconds=90):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end
        time.sleep(0.05)


@pytest.fixture
def run(tmp_path):
    """run(grid file there?): the App whose matchup, of observations of months the model does have and of a month it
    does not have, has finished."""
    apps = []

    def started(with_grid):
        output(tmp_path / "sim/out_2000.nc", ("yh", "xh"), nominal=True)
        if with_grid:
            grid(tmp_path / "sim/ocean_static.nc", ("geolon", "geolat"), dims=("yh", "xh"))
        observations(tmp_path / "good", *AT)
        observations(tmp_path / "late", *AT, month=7)
        (tmp_path / "run.py").write_text(textwrap.dedent("""
            import oceanval
            if __name__ == "__main__":
                for source in ("good", "late"):
                    oceanval.add_point_comparison(name="temperature", source=source, model_variable="thetao", obs_path=source)
                oceanval.matchup(sim_dir="sim", start=2000, end=2000, n_dirs_down=0, cores=1, ask=False,
                                 point_time_res=["year", "month"])
        """))
        app = App(cwd=str(tmp_path))
        apps.append(app)
        app.leftovers_asked = True
        app.start()
        app.action = "matchup"
        app.start_run(["script", str(tmp_path / "run.py")], "python run.py")
        wait_for(lambda: app.matchup_progress and app.matchup_progress["finished"] and app.view != "running")
        return app

    yield started
    for app in apps:
        app.close()


def test_the_reasons_are_kept_and_shown(run, browser, tmp_path):
    app = run(True)
    progress = app._matchup_progress_state()
    states = {item["key"].split("|")[2].lower(): item["state"] for item in progress["items"]}
    assert states == {"good": "made", "late": "not_made"}
    late = next(item for item in progress["items"] if "|late|" in item["key"].lower())
    assert "at a time the model has output for" in late["reason"]
    said = {message["warn"]: message["text"] for message in progress["messages"]}
    assert "ocean_static.nc" in said[False] and said[True].lower().startswith("no matchup was made for temperature (late")
    tab = browser.new_page(viewport={"width": 1400, "height": 900})
    try:
        tab.goto(app.url)
        tab.wait_for_selector("#run-messages:not([hidden])")
        lines = tab.locator("#run-messages .group__line")
        assert lines.count() == 2
        assert tab.locator("#run-messages .group__line.is-warn").inner_text() == said[True]
        tab.screenshot(path=str(tmp_path / "page.png"), full_page=True)
    finally:
        tab.close()


def test_a_run_that_made_nothing_says_why(run, browser):
    app = run(False)
    messages = [message["text"] for message in app._matchup_progress_state()["messages"]]
    assert any("only nominal" in text and "same folder" in text for text in messages)
    tab = browser.new_page(viewport={"width": 1400, "height": 900})
    try:
        tab.goto(app.url)
        tab.wait_for_selector("#run-messages .group__line.is-warn")
        assert "only nominal" in tab.inner_text("#run-messages")
    finally:
        tab.close()
