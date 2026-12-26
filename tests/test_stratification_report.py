"""The stratification page of a validation report, through a real matchup of the
small model of strat_model and validate (concise): its sections, figures and
tables, numbered without a gap, what omit leaves out, the statistics written,
and the temperature and salinity pages that come with it."""

import glob
import html
import re

import pandas as pd
import pytest

import oceanval
from figure_code_checks import check_every_figure_has_its_code, check_the_code_draws_each_figure
from oceanval import ices
from strat_model import WET_LEVELS, _casts, _s_levels


def text_of(path):
    text = open(path).read()
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)))


@pytest.fixture(scope="module")
def report(tmp_path_factory):
    folder = tmp_path_factory.mktemp("strat_report")
    centres = _s_levels(folder / "sim")
    observations = _casts(lambda i, j: centres[0, j, i], lambda i, j: centres[WET_LEVELS - 1, j, i])
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(ices, "download_point_data", lambda recipe, start, end, lon, lat: observations.copy())
        oceanval.reset()
        try:
            oceanval.add_point_comparison(
                name="stratification", model_variable="votemper", salinity_variable="vosaline",
                recipe={"stratification": "ices"}, start=2012, end=2012,
            )
            oceanval.matchup(sim_dir=str(folder / "sim"), start=2012, end=2012, ask=False, cores=1,
                             out_dir=str(folder), thickness="e3t")
        finally:
            oceanval.reset()
    out_dir = folder / "report"
    # the scatter plot left out of the stratification page only
    oceanval.validate(data_dir=str(folder), out_dir=str(out_dir), test=True, figure_code=True,
                      omit={"stratification": ["strat_scatter"]})
    yield folder, out_dir
    oceanval.reset()


def pages(out_dir):
    return glob.glob(str(out_dir / "oceanval_report/_build/html/notebooks/*.html"))


def page(out_dir, name):
    found = [x for x in pages(out_dir) if x.endswith(f"{name}.html")]
    assert len(found) == 1, pages(out_dir)
    return text_of(found[0])


def test_the_stratification_page_has_its_sections_numbered_without_a_gap(report):
    _, out_dir = report
    text = page(out_dir, "ICES_all_stratification")
    for heading in ("Seasonal cycle of stratification", "Stratification in summer", "Statistics",
                    "Data Sources for validation of stratification of the water column"):
        assert heading in text
    assert "5 casts of ICES observations (2012)" in text
    # the mixed layer depth's definition, GLORYS12's by default
    assert "0.01 kg m⁻³ above that at the surface, and never less than 10 m, as Copernicus Marine" in text
    assert "It needs the salinity: casts without it have none." in text
    stats_measures = pd.read_csv(out_dir / "oceanval_results" / "stratification_ICES_statistics.csv").Measure
    assert not stats_measures.str.contains("<").any()
    # none of a point page's figures of values
    assert "Depth-resolved comparisons" not in text and "Performance of model" not in text
    for word, count in (("Figure", 3), ("Table", 2)):
        found = [int(x) for x in re.findall(rf"{word} (\d+) ?:", text)]
        assert found == list(range(1, count + 1)), (word, found)


def test_omit_leaves_out_the_scatter_plot_and_concise_the_map_of_the_casts(report):
    _, out_dir = report
    text = page(out_dir, "ICES_all_stratification")
    assert "Model versus observations" not in text
    assert "Locations of the ICES casts" not in text


def test_the_statistics_are_written_whatever_is_shown(report):
    _, out_dir = report
    stats = pd.read_csv(out_dir / "oceanval_results" / "stratification_ICES_statistics.csv")
    assert len(stats) == 4 and (stats["Number of casts"] == 5).all()
    # the casts are the model's own, so the model has no bias
    assert stats.Bias.abs().max() < 1e-3
    agreement = pd.read_csv(out_dir / "oceanval_results" / "stratification_ICES_agreement.csv")
    assert (agreement.Agreement == "100%").all()


def test_the_temperature_and_salinity_pages_come_with_it(report):
    _, out_dir = report
    assert "Depth-resolved comparisons" in page(out_dir, "ICES_all_temperature")
    assert "Depth-resolved comparisons" in page(out_dir, "ICES_all_salinity")
    assert page(out_dir, "summary")


def test_the_code_of_each_figure_draws_it_again(report, tmp_path):
    _, out_dir = report
    html_dir = str(out_dir / "oceanval_report/_build/html/notebooks")
    check_every_figure_has_its_code(html_dir, str(out_dir / "oceanval_results"))
    check_the_code_draws_each_figure(html_dir, str(tmp_path))
    drawn = "".join(open(p).read() for p in glob.glob(f"{tmp_path}/*.py"))
    assert "plotnine_figures.stratification_cycle(" in drawn


def test_the_map_of_point_matchups_has_the_font_of_the_other_pages(report, browser):
    _, out_dir = report
    [path] = [x for x in pages(out_dir) if x.endswith("matchup_map.html")]
    [other] = [x for x in pages(out_dir) if x.endswith("ICES_all_temperature.html")]
    look = """selector => { const style = getComputedStyle(document.querySelector(selector));
        return [style.fontFamily.toLowerCase().split(", ").slice(0, 7), parseFloat(style.fontSize).toFixed(1), style.fontWeight,
            style.color]; }"""
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    try:
        page.goto(f"file://{other}")
        heading, text = page.evaluate(look, ".jp-Notebook h1"), page.evaluate(look, ".jp-Notebook p")
        assert "system-ui" in heading[0]
        page.goto(f"file://{path}")
        page.wait_for_function("OceanValMap.state().ready")
        assert page.evaluate(look, ".ov-map-page h1") == heading
        assert page.evaluate(look, ".ov-map-lede") == text
        for part in (".ov-map-pick", ".ov-map-about", ".ov-map-values", ".ov-map-month select"):
            assert page.evaluate(look, part)[0] == text[0], part
        figure = page.evaluate("Bokeh.documents[Bokeh.documents.length - 1].roots()[0].below[0].major_label_text_font")
        assert figure.lower().replace("'", '"').split(", ") == text[0]
    finally:
        page.close()


def test_the_map_of_point_matchups_shows_the_casts_and_their_measures(report, browser):
    """The report's map (oceanval.matchup_map) of a matchup of measures: the bias of the surface minus bottom
    temperature on the map, and in the pop-out the cast's temperature with its measures under it."""
    folder, out_dir = report
    [path] = [x for x in pages(out_dir) if x.endswith("matchup_map.html")]
    assert all('<a href="matchup_map.html">' in open(x).read() for x in pages(out_dir))
    matched = folder / "oceanval_matchups/point/all/stratification/ICES/ICES_all_stratification.csv"
    measures = pd.read_csv(matched)
    profiles = pd.read_csv(str(matched).replace(".csv", "_profiles.csv.gz"))
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    problems = []
    page.on("pageerror", lambda error: problems.append(str(error)))
    try:
        page.goto(f"file://{path}")
        assert page.locator(".ov-map-pick").all_inner_texts() == ["Salinity (ICES)", "Stratification (ICES)", "Temperature (ICES)"]
        page.get_by_role("button", name="Stratification (ICES)").click()
        page.wait_for_function("OceanValMap.state().ready && OceanValMap.state().shown === 'm02'")
        assert page.evaluate("OceanValMap.state().locations") == len(measures.loc[:, ["lon", "lat"]].drop_duplicates())
        # the first by longitude, then latitude, as the page has them
        lon, lat = measures.sort_values(["lon", "lat"]).iloc[0][["lon", "lat"]]
        mine = measures[(measures.lon == lon) & (measures.lat == lat)]
        page.mouse.click(*page.evaluate("OceanValMap.where(0)"))
        page.wait_for_function("OceanValMap.state().drawn && OceanValMap.state().drawn.model.length")
        cast = profiles[(profiles.lon == lon) & (profiles.lat == lat)].sort_values(["year", "month", "day", "depth"])
        cast = cast[(cast.month == cast.month.iloc[0]) & (cast.day == cast.day.iloc[0])]
        drawn = page.evaluate("OceanValMap.state().drawn")
        assert drawn["model"] == pytest.approx(cast.model.tolist(), rel=1e-5)
        assert drawn["observation"] == pytest.approx(cast.observation.tolist(), rel=1e-5)
        first = mine[(mine.month == cast.month.iloc[0]) & (mine.day == cast.day.iloc[0])]
        rows = [x.split("\t") for x in page.inner_text("#ov-map-measures tbody").split("\n")]
        assert [x[0].split(" (")[0] for x in rows] == [
            {"dt": "Surface minus bottom temperature", "pea_t": "Thermal potential energy anomaly",
             "pea": "Potential energy anomaly", "mld": "Mixed layer depth"}[x]
            for x in ("dt", "pea_t", "pea", "mld") if x in set(first.measure)
        ]
        dt = first[first.measure == "dt"].iloc[0]
        assert [float(x.replace("−", "-")) for x in rows[0][1:]] == pytest.approx([dt.observation, dt.model], rel=1e-3)
        page.screenshot(path=str(folder / "map.png"))
    finally:
        page.close()
    assert problems == []
