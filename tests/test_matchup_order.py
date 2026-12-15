"""The order matchup makes its matchups in, and what the window is told of them. The run that\nchecks the order, and the news of each matchup, is TestMultipleSources' in test_gridded_matchups.py."""

import os
import shutil

import pytest

import oceanval
import oceanval.matchall as matchall
from oceanval import live, prompts
from oceanval.session import session_info



@pytest.fixture(autouse=True)
def clean_matchups():
    oceanval.reset()
    session_info["failed_gridded"] = []
    shutil.rmtree("oceanval_matchups", ignore_errors=True)
    yield
    shutil.rmtree("oceanval_matchups", ignore_errors=True)
    oceanval.reset()
    session_info["failed_gridded"] = []


def register(gridded_vertical, point_vertical):
    """One gridded and one point source of temperature per vertical setting."""
    for source, vertical in gridded_vertical:
        oceanval.add_gridded_comparison(
            name="temperature",
            obs_path="data/evaldata/gridded/nws/temperature",
            source=source,
            model_variable="votemper",
            obs_variable="votemper",
            climatology=True,
            start=2000,
            end=2010,
            obs_adder=273.15,
            vertical=vertical,
        )
    for source, vertical in point_vertical:
        oceanval.add_point_comparison(
            name="temperature",
            obs_path="data/evaldata/point/nws/all/temperature",
            source=source,
            model_variable="votemper",
            vertical=vertical,
            obs_adder=273.15,
        )


def test_failures_of_the_first_gridded_run_are_kept(monkeypatch):
    register([("foo", True), ("bar", False)], [("bar", False)])

    failures = []

    def retried(ask=True, **kwargs):
        failures.extend(x["source"] for x in session_info["failed_gridded"])

    def run(var_choice=None, reset_failures=True, **kwargs):
        if reset_failures:
            session_info["failed_gridded"] = []
        for variable, source in var_choice:
            session_info["failed_gridded"].append(
                {"variable": variable, "source": source, "error": "x"}
            )

    monkeypatch.setattr(matchall, "gridded_matchup", run)
    monkeypatch.setattr(matchall, "retry_failed_gridded", retried)

    oceanval.matchup(
        sim_dir="data/example",
        start=2000,
        end=2000,
        ask=False,
        thickness="data/example/e3t.nc",
        cores=1,
    )

    # the non-vertical run failed too, and its failure survives the vertical run
    assert failures == ["bar", "foo"]


def test_the_observations_read_are_told_in_a_window_only():
    told = matchall._Told(None)
    heard = []
    with prompts.told_by(heard.append):
        told.observing("point", "nitrate", "ices", "surface")
        told.observed("gridded", "temperature", "nsbc")
    assert heard == [
        {"kind": "observations", "key": live.matchup_key("point", "nitrate", "ices", "surface"), "state": "reading"},
        {"kind": "observations", "key": live.matchup_key("gridded", "temperature", "nsbc"), "state": "read"},
    ]
    # at a terminal, nothing
    told.observing("point", "nitrate", "ices", "surface")
    assert len(heard) == 2


def test_the_files_read_are_counted_in_a_window_only(monkeypatch):
    """At a terminal no watcher is started (see oceanval.cdo_watch)."""
    register([("bar", False)], [])
    started = []
    monkeypatch.setattr(matchall.cdo_watch, "_start", lambda *args: started.append(args))

    oceanval.matchup(
        sim_dir="data/example",
        start=2000,
        end=2000,
        ask=False,
        thickness="data/example/e3t.nc",
        cores=1,
    )
    assert started == []

    oceanval.reset()
    shutil.rmtree("oceanval_matchups", ignore_errors=True)
    register([("bar", False)], [])
    with prompts.told_by(lambda news: None, "marker "):
        oceanval.matchup(
            sim_dir="data/example",
            start=2000,
            end=2000,
            ask=False,
            thickness="data/example/e3t.nc",
            cores=1,
        )
    # in a window, one for the gridded matchup's files
    assert [(marker, key) for marker, key, paths in started] == [
        ("marker ", live.matchup_key("gridded", "temperature", "bar"))
    ]
    assert len(started[0][2]) > 0 and all(os.path.exists(path) for path in started[0][2])
