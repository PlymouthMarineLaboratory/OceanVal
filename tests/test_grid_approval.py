"""The user is told of a grid file the coordinates are read from (oceanval.grid_beside), and approves it, on the page
that lists the files in Analyze and in Validate."""

import pytest

import oceanval
from oceanval import extent, matchall, prompts
from oceanval.app import App
from test_analysis_app import setup_form
from test_app import get_json, leftover_dir, post, wait_for  # noqa: F401 (leftover_dir is autouse)
from test_grid_beside import AT, add, afresh, grid, observations, output  # noqa: F401 (afresh is autouse)

WAITING = (409, {"ok": False, "error": "Approve the file the coordinates are read from first."})


@pytest.fixture
def app(tmp_path):
    app = App(cwd=str(tmp_path))
    app.start()
    yield app
    app.close()


class TestTheGridFiles:
    def test_each_is_listed_once_with_its_variables(self, tmp_path):
        one = output(tmp_path / "sim/a_2000.nc")
        two = output(tmp_path / "sim/b_2000.nc", name="so")
        beside = grid(tmp_path / "sim/mesh_mask.nc")
        [found] = extent.grids_beside([(one, "thetao"), (two, "so"), (one, "thetao")], tmp_path / "sim")
        assert (found["path"], found["file"], found["variables"]) == (beside, "mesh_mask.nc", ["thetao", "so"])
        assert (found["lon"], found["lat"], found["nominal"]) == ("nav_lon", "nav_lat", False)

    def test_nominal_axes_are_told_apart(self, tmp_path):
        path = output(tmp_path / "sim/a_2000.nc", ("yh", "xh"), nominal=True)
        grid(tmp_path / "sim/ocean_static.nc", ("geolon", "geolat"), dims=("yh", "xh"))
        assert [found["nominal"] for found in extent.grids_beside([(path, "thetao")])] == [True]

    def test_nothing_for_output_with_its_own_or_with_none_to_use(self, tmp_path):
        # a grid file says where its own field is
        own = grid(tmp_path / "own/mesh_mask.nc")
        alone = output(tmp_path / "alone/a_2000.nc")
        assert extent.grids_beside([(own, "nav_lon"), (alone, "thetao"), ("missing.nc", "thetao")]) == []


def to_analyze_files(app, tick_shift=True):
    post(app, "/api/choose", {"action": "analyze_menu"})
    post(app, "/api/model_type", {"kind": "biogeochemistry"})
    post(app, "/api/choose", {"action": "analyze"})
    assert post(app, "/api/setup", {"form": dict(setup_form(app), ndown="0")}) == (200, {"ok": True})
    wait_for(lambda: app.analyze_found["status"] != "reading")
    rows = [{"name": "Temperature", "model_variable": "thetao"}]
    assert post(app, "/api/analyze_variables", {"rows": rows}) == (200, {"ok": True})
    wait_for(lambda: app.analyze_check is not None and app.analyze_check.status != "running")
    return get_json(app, "/api/state")[1]["analyze"]["check"]


class TestAnalyze:
    def test_it_waits_until_the_file_is_approved(self, app, tmp_path):
        output(tmp_path / "sim/out_2000.nc")
        beside = grid(tmp_path / "sim/mesh_mask.nc")
        check = to_analyze_files(app)
        assert [(each["path"], each["variables"]) for each in check["grids"]] == [(beside, ["thetao"])]
        assert post(app, "/api/analyze_files") == WAITING
        assert post(app, "/api/analyze_files", {"grids": ["another.nc"]}) == WAITING
        assert app.view == "analyze_files"
        assert post(app, "/api/analyze_files", {"grids": [beside]}) == (200, {"ok": True})
        assert app.view == "analyze_options"

    def test_the_page(self, app, tmp_path, browser):
        output(tmp_path / "sim/out_2000.nc")
        grid(tmp_path / "sim/mesh_mask.nc")
        to_analyze_files(app)
        page = browser.new_page(viewport={"width": 1400, "height": 1000})
        try:
            page.goto(app.url)
            page.wait_for_selector("#af-grids:not([hidden])")
            said = page.inner_text("#af-grids")
            assert "The coordinates are read from a separate file" in said
            assert "no longitudes and latitudes for thetao" in said and "mesh_mask.nc (nav_lon and nav_lat)" in said
            assert page.is_disabled("#af-continue")
            assert "is-needed" in page.get_attribute("#af-grids-approve", "class")
            page.check("#af-grids-approve")
            page.wait_for_selector("#af-continue:enabled")
            page.uncheck("#af-grids-approve")
            page.wait_for_selector("#af-continue:disabled")
            page.check("#af-grids-approve")
            page.click("#af-continue")
            wait_for(lambda: app.view == "analyze_options")
            # still approved after Back, as the file is the same
            page.click("#back-open")
            page.wait_for_selector("#af-continue:enabled")
            assert page.is_checked("#af-grids-approve")
            # but not once another file is used
            page.click("#back-open")
            wait_for(lambda: app.view == "analyze_variables")
            grid(tmp_path / "sim/mesh_mask.nc", shift=2)
            page.wait_for_selector("#av-continue:enabled")
            page.click("#av-continue")
            page.wait_for_selector("#af-grids:not([hidden])")
            wait_for(lambda: app.analyze_check.status == "done")
            page.wait_for_function("!document.querySelector('#af-grids-approve').checked")
            assert page.is_disabled("#af-continue")
        finally:
            page.close()


def asked(**more):
    """What matchup asks of the matchups, which is answered no."""
    questions = []

    def answer(question, choices, details=None):
        questions.append(details)
        return "n"

    with prompts.answered_by(answer):
        oceanval.matchup(sim_dir="sim", start=2000, end=2000, ask=True, n_dirs_down=0,
                         point_time_res=["year", "month"], cores=1, **more)
    return questions[-1]


SCRIPT = """
import oceanval
oceanval.add_point_comparison(name="temperature", source="mine", model_variable="thetao", obs_path="obs")
oceanval.matchup(sim_dir="sim", start=2000, end=2000, ask=True, n_dirs_down=0, point_time_res=["year", "month"], cores=1)
"""


class TestValidate:
    def test_the_question_has_the_file(self, tmp_path, capsys):
        output(tmp_path / "sim/out_2000.nc")
        beside = grid(tmp_path / "sim/mesh_mask.nc")
        add("mine", observations("obs", *AT))
        assert [each["path"] for each in asked()["grids"]] == [beside]
        # said at a terminal before it asks
        assert capsys.readouterr().out.count(f"is read from {beside}") == 1

    def test_raw_fvcom_has_none(self):
        assert matchall._find_grids(None, {}, True) == []

    def test_the_page(self, app, tmp_path, browser):
        output(tmp_path / "sim/out_2000.nc")
        beside = grid(tmp_path / "sim/mesh_mask.nc")
        observations("obs", *AT)
        (tmp_path / "matchup.py").write_text(SCRIPT)
        app.action = "matchup"
        app.start_run(["matchup", str(tmp_path / "matchup.py")], "python matchup.py")
        page = browser.new_page(viewport={"width": 1400, "height": 1000})
        try:
            page.goto(app.url)
            page.wait_for_selector("#review-grids:not([hidden])", timeout=90000)
            assert "mesh_mask.nc (nav_lon and nav_lat)" in page.inner_text("#review-grids")
            assert page.is_disabled("#review-yes")
            question = app.question
            assert post(app, "/api/answer", {"id": question.id, "answer": "y"}) == WAITING
            assert app.question is question
            page.check("#review-grids-approve")
            page.wait_for_selector("#review-yes:enabled")
            page.click("#review-yes")
            wait_for(lambda: app.question is None or app.view != "running")
            assert not app.approval_waiting(question.id, "y", [beside])
        finally:
            page.close()
