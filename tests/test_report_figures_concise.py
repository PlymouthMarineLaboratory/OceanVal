"""The concise report of test_report_figures.py's matchup, which leaves out every newer figure (the density
scatter, peak month, zonal lines, Hovmöller diagrams, mean profiles and depth maps) and has no figure code. It is in
a file of its own so that a CI job builds it while another builds the detailed report, which takes much longer."""

import oceanval
import pytest
from figure_code_checks import check_no_figure_code
from test_report_figures import CAPTIONS, check_every_page_ran_and_numbers_its_figures_without_a_gap, match_up, page


@pytest.fixture(scope="module")
def omitted(tmp_path_factory):
    folder = tmp_path_factory.mktemp("figures")
    match_up(folder)
    omitted = folder / "omitted"
    oceanval.validate(
        data_dir=str(folder), out_dir=str(omitted), concise=True, omit=["point_profiles"], test=True,
    )
    yield omitted
    oceanval.reset()


def test_without_figure_code_nothing_is_saved_for_it(omitted):
    check_no_figure_code(str(omitted / "oceanval_report/_build/html"), str(omitted / "oceanval_results"))


def test_every_page_ran_and_numbers_its_figures_without_a_gap(omitted):
    check_every_page_ran_and_numbers_its_figures_without_a_gap(omitted)


def test_each_new_figure_is_left_out_by_omit(omitted):
    temperature = page(omitted, "foo_temperature")
    for item, caption in CAPTIONS.items():
        assert caption not in temperature, item
    assert "in each depth range, over every observation matched up in it" not in page(omitted, "baz_all_temperature")
