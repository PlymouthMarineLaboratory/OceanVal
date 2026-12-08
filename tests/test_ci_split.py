"""tests/ci_split.py, which shares the tests out between the CI jobs: every test runs in exactly one job, a unit
(what shares a module fixture) is never cut, and every job works out the same packing."""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ci_split  # noqa: E402

NODEIDS = [
    "tests/test_report_statistics.py::test_a",
    "tests/test_report_statistics.py::test_b[x-1]",
    "tests/test_sim_plots.py::test_each_figure_is_drawn_by_the_code_it_copies[daily]",
    "tests/test_sim_plots.py::test_each_figure_is_drawn_by_the_code_it_copies[grids]",
    "tests/test_sim_plots.py::test_the_annual_mean_is_mapped_from_fewer_than_12_months[short_mixed-months1]",
    "tests/test_sim_plots.py::test_every_simulation_has_its_own_colour",
    "tests/test_sim_plots.py::TestTransectDifference::test_months_are_kept_apart",
    "tests/test_matchups.py::TestMatchup::test_one",
    "tests/test_matchups.py::TestMatchup::test_two[a]",
    "tests/test_matchups.py::test_module_level",
    "tests/test_app.py::test_page[one]",
    "tests/test_app.py::test_page[two]",
    "tests/test_app.py::TestWindow::test_back",
]


def test_the_units_of_each_kind_of_file():
    unit = ci_split.unit_of
    assert unit(NODEIDS[0]) == unit(NODEIDS[1]) == "tests/test_report_statistics.py"
    assert unit(NODEIDS[2]) == "tests/test_sim_plots.py[daily]"
    assert unit(NODEIDS[3]) == "tests/test_sim_plots.py[grids]"
    assert unit(NODEIDS[4]) == "tests/test_sim_plots.py[short_mixed]"
    assert unit(NODEIDS[5]) == "tests/test_sim_plots.py"
    assert unit(NODEIDS[6]) == "tests/test_sim_plots.py::TestTransectDifference"
    assert unit(NODEIDS[7]) == unit(NODEIDS[8]) == "tests/test_matchups.py::TestMatchup"
    assert unit(NODEIDS[9]) == "tests/test_matchups.py"
    assert unit(NODEIDS[10]) == unit(NODEIDS[11]) == "tests/test_app.py::test_page"
    assert unit(NODEIDS[12]) == "tests/test_app.py::TestWindow::test_back"


@pytest.mark.parametrize("workers", [1, 3])
def test_every_unit_is_in_exactly_one_job_and_the_packing_is_the_same_each_time(workers):
    units = ci_split.unit_times(NODEIDS, {"tests/test_sim_plots.py[daily]": 300.0})
    packed = ci_split.pack(units, 4, workers)
    assert set(packed) == set(units)
    assert set(packed.values()) <= {1, 2, 3, 4}
    # the same from the units in another order, as each job collects them
    assert ci_split.pack(dict(reversed(list(units.items()))), 4, workers) == packed


def test_a_unit_without_a_time_is_given_the_default():
    units = ci_split.unit_times(NODEIDS, {})
    assert set(units.values()) == {ci_split.DEFAULT}


@pytest.mark.parametrize("workers", [1, 2])
def test_the_longest_units_go_to_different_jobs(workers):
    units = {"a": 500.0, "b": 400.0, "c": 300.0, "d": 100.0, "e": 100.0, "f": 100.0}
    packed = ci_split.pack(units, 3, workers)
    assert len({packed["a"], packed["b"], packed["c"]}) == 3
    assert max(ci_split.job_seconds(units, packed, 3, workers)) == 500.0
    if workers == 2:
        # the short ones go with the shortest of the long, whose job they do not lengthen
        assert packed["d"] == packed["e"] == packed["f"] == packed["c"]


def test_the_units_of_one_file_are_counted_as_one_worker():
    # loadfile runs a file's tests on one worker: two of its units in a job take their sum
    units = {"tests/test_app.py::test_a": 100.0, "tests/test_app.py::test_b": 100.0, "tests/test_x.py": 100.0}
    packed = {unit: 1 for unit in units}
    assert ci_split.job_seconds(units, packed, 1, 3) == [200.0]
    # so with room elsewhere they are packed into different jobs
    packed = ci_split.pack(units, 2, 3)
    assert packed["tests/test_app.py::test_a"] != packed["tests/test_app.py::test_b"]


def test_a_job_does_not_take_more_than_its_workers_share():
    units = {f"u{n}": 100.0 for n in range(12)}
    packed = ci_split.pack(units, 3, 2)
    assert sorted(ci_split.job_seconds(units, packed, 3, 2)) == [200.0, 200.0, 200.0]


def test_parse_group():
    assert ci_split.parse_group("3/20") == (3, 20)
    with pytest.raises(ValueError):
        ci_split.parse_group("21/20")


def test_the_times_are_the_median_of_the_runs_by_unit(tmp_path):
    for run, seconds in (("one", 10), ("two", 30), ("three", 20)):
        folder = tmp_path / run / "durations-linux-1"
        folder.mkdir(parents=True)
        (folder / "durations-1.xml").write_text(
            '<testsuites><testsuite>'
            f'<testcase classname="tests.test_matchups.TestMatchup" name="test_one" time="{seconds}"/>'
            '<testcase classname="tests.test_matchups.TestMatchup" name="test_two[a]" time="1"/>'
            '<testcase classname="tests.test_report_statistics" name="test_a" time="5"/>'
            '</testsuite></testsuites>'
        )
    path = tmp_path / "durations.json"
    units = ci_split.update([str(tmp_path / run) for run in ("one", "two", "three")], path=str(path))
    assert units == {"tests/test_matchups.py::TestMatchup": 21.0, "tests/test_report_statistics.py": 5.0}
    assert json.loads(path.read_text())["units"] == units
    assert ci_split.load(str(path)) == units


def test_the_durations_file_is_read():
    # the committed times are seconds of test files' units (a unit of a file since removed does no harm)
    for unit, seconds in ci_split.load().items():
        assert seconds >= 0
        assert unit.startswith("tests/test_"), unit
