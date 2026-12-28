"""The phytoplankton community composition of analyze() and compare_simulations()
(see oceanval.analysis_community): the share of each type of phytoplankton in
their total, mapped as the annual mean and month by month, the dominant type, and
the shares through the mean seasonal cycle as stacked area plots. And its place in
the window: the variables page's section, the options page's pop-out and the script.

The simulations are tests/simulations.py's with their diatoms (P1_Chl) and
flagellates (P2_Chl) made different: P2_Chl is P1_Chl times (0.5 + the column) times
a scale, so the diatoms' share of the means is 100 / (1 + (0.5 + column) * scale) in
every month, and they are dominant in the first column only."""

import ast
import glob
import itertools
import os

import matplotlib
import netCDF4
import numpy as np
import pandas as pd
import pytest
import xarray as xr

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import to_hex, to_rgb  # noqa: E402

import figure_code_checks as checks  # noqa: E402
import oceanval  # noqa: E402
from oceanval import analysis, analysis_community, analysis_forms, analysis_examples  # noqa: E402
from oceanval import analysis_plots as ap  # noqa: E402
from oceanval import analysis_report, sim_compare  # noqa: E402
from oceanval import sim_plots as sp  # noqa: E402
from oceanval.app import App  # noqa: E402
from oceanval.map_land import LAND  # noqa: E402
from conftest import no_book  # noqa: E402
from simulations import write_analysis_regions, write_analysis_simulation  # noqa: E402
from test_app import get_json, leftover_dir, post, wait_for  # noqa: E402,F401 (leftover_dir is autouse)
from viewer_simulations import fvcom_months  # noqa: E402

TYPES = {"Diatoms": "P1_Chl", "Flagellates": "P2_Chl"}
COMMUNITY = {"types": TYPES, "start": 2013, "end": 2014}
STATIONS = {"North": [-3.0, 53.0]}


def write_community_simulation(root, scale=1.0):
    """tests/simulations.py's monthly simulation, its P2_Chl made P1_Chl times (0.5 + column) * scale."""
    write_analysis_simulation(root, years=(2013, 2014), daily=False)
    for path in glob.glob(os.path.join(root, "*", "*ptrc_T.nc")):
        with xr.open_dataset(path) as ds:
            ds = ds.load()
        attrs = ds["P2_Chl"].attrs
        column = xr.DataArray(0.5 + np.arange(ds.sizes["lon"]), dims="lon")
        ds["P2_Chl"] = (ds["P1_Chl"] * column * scale).astype("f4").transpose(*ds["P1_Chl"].dims)
        ds["P2_Chl"].attrs = attrs
        os.remove(path)
        ds.to_netcdf(path)
    return root


def diatom_share(columns, scale=1.0):
    return 100 / (1 + (0.5 + np.arange(columns)) * scale)


def expected_shares(sim):
    """The diatoms' share of the annual mean in each cell, worked out from the simulation's files with xarray."""
    first, second = [], []
    for path in sorted(glob.glob(os.path.join(sim, "*", "*ptrc_T.nc"))):
        with xr.open_dataset(path) as ds:
            first.append(ds["P1_Chl"].values)
            second.append(ds["P2_Chl"].values)
    first, second = np.concatenate(first).mean(axis=0), np.concatenate(second).mean(axis=0)
    return 100 * first / (first + second)


def shares_of(path):
    with xr.open_dataset(path) as ds:
        return np.squeeze(ds["share"].values)


def titles_of(fig):
    return [ax.get_title() for ax in fig.axes if ax.get_visible() and ax.get_title()]


def check_series_layout(fig, names):
    """The figure of stacked shares: the legend of the types (names, in the community's
    colours) above every panel; one label of the y-axis, which the panels share, and none
    on a panel; each panel's own months (the x-axis is not shared)."""
    fig.canvas.draw()
    panels = [ax for ax in fig.axes if ax.get_visible()]
    assert len(fig.legends) == 1
    legend = fig.legends[0]
    assert [text.get_text() for text in legend.get_texts()] == names
    top = max(ax.get_window_extent().y1 for ax in panels)
    assert legend.get_window_extent().y0 >= top
    assert fig.get_supylabel() == ap.SHARE_LEGEND
    assert all(ax.get_ylabel() == "" for ax in panels)
    for ax in panels:
        assert [label.get_text() for label in ax.get_xticklabels() if label.get_visible()][::11] == ["Jan", "Dec"]
        fills = [to_hex(collection.get_facecolor()[0]) for collection in ax.collections]
        assert fills == [colour.lower() for colour in analysis_community.colours(names)]


def check_map_titles_clear(fig):
    """Each map's title is within the figure and clear of every other map: a figure of
    maps sized for a colour bar at the right, with its bar below, had maps too tall for
    their rows, each title over the map above and the top row's cut off."""
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    maps = [ax for ax in fig.axes if ax.get_visible() and ax.get_title()]
    assert maps
    for ax in maps:
        title = ax.title.get_window_extent(renderer)
        assert title.y1 <= fig.bbox.y1 + 0.5, (ax.get_title(), title.y1, fig.bbox.y1)
        over = [other.get_title() for other in maps if other is not ax and title.overlaps(other.get_window_extent(renderer))]
        assert over == [], (ax.get_title(), over)


# ---- the types of ERSEM, and the checks ----


def test_ersems_four_types_are_found_by_any_of_their_names():
    expected = ["Diatoms", "Nanophytoplankton", "Picophytoplankton", "Microphytoplankton"]
    found = analysis_community.ersem_types(["P1_Chl", "P2_Chl", "P3_Chl", "P4_Chl", "thetao"])
    assert list(found) == expected and list(found.values()) == ["P1_Chl", "P2_Chl", "P3_Chl", "P4_Chl"]
    assert list(analysis_community.ersem_types(["P1chl", "P2chl", "P3chl", "P4chl"]).values()) == [
        "P1chl", "P2chl", "P3chl", "P4chl"]
    # all four are needed
    assert analysis_community.ersem_types(["P1_Chl", "P2_Chl", "P3_Chl"]) is None
    assert analysis_community.ersem_types([]) is None


# ---- the colours of the types ----

# Machado, Oliveira and Fernandes (2009): protanopia and deuteranopia at severity 1, on linear RGB
CVD = {
    "protanopia": [[0.152286, 1.052583, -0.204868], [0.114503, 0.786281, 0.099216], [-0.003882, -0.048116, 1.051998]],
    "deuteranopia": [[0.367322, 0.860646, -0.227968], [0.280085, 0.672501, 0.047413], [-0.011820, 0.042940, 0.968881]],
}


def oklab(colour, vision=None):
    """colour in OKLab (Ottosson 2020), as seen with normal vision or with vision, one of CVD."""
    rgb = np.array(to_rgb(colour))
    linear = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    if vision:
        linear = np.clip(np.array(CVD[vision]) @ linear, 0, 1)
    lms = np.array([[0.4122214708, 0.5363325363, 0.0514459929], [0.2119034982, 0.6806995451, 0.1073969566],
                    [0.0883024619, 0.2817188376, 0.6299787005]]) @ linear
    return np.array([[0.2104542553, 0.7936177850, -0.0040720468], [1.9779984951, -2.4285922050, 0.4505937099],
                     [0.0259040371, 0.7827717662, -0.8086757660]]) @ np.cbrt(lms)


def difference(first, second):
    """The smallest difference (OKLab distance x100) of two colours seen with normal vision,
    protanopia or deuteranopia: 8 or more is easily told apart."""
    return min(100 * np.linalg.norm(oklab(first, vision) - oklab(second, vision)) for vision in (None, *CVD))


def test_colour_blind_readers_can_tell_the_types_colours_apart():
    colours = analysis_community.COLOURS
    assert len(set(colours)) == 8
    # ERSEM's four, on the map of the dominant type, where any two can be side by side
    for first, second in itertools.combinations(colours[:4], 2):
        assert difference(first, second) >= 15
    # neighbours in the stacked series, of all eight
    for first, second in zip(colours, colours[1:]):
        assert difference(first, second) >= 13
    # each apart from the land beneath the maps and the white around them
    for colour in colours:
        assert difference(colour, LAND) >= 15 and difference(colour, "white") >= 15
    # a ninth type starts them again
    assert analysis_community.colours(range(10)) == list(colours) + list(colours[:2])


@pytest.mark.parametrize(
    "community, said",
    [
        ({"types": {"Diatoms": "P1_Chl"}, "start": 2013, "end": 2014}, "at least two types"),
        ({"types": {"Diatoms": "P1_Chl", "diatoms!": "P2_Chl"}, "start": 2013, "end": 2014}, "would name their files the same"),
        ({"types": TYPES, "start": 2014, "end": 2013}, "is before its start"),
        ({"types": TYPES, "start": 2013}, "no end year"),
        ({"types": TYPES, "start": 2013, "end": 2014, "layer": "bottom"}, "give only types, start and end"),
        ({"types": {"Diatoms": "P1_Chl", "Flagellates": ""}, "start": 2013, "end": 2014}, "Give the model variable"),
        ("P1_Chl", "must be a dict"),
    ],
)
def test_what_is_wrong_with_a_community_is_said(community, said):
    with pytest.raises(ValueError, match=said):
        analysis_community.check(community)


def test_each_type_is_worked_out_as_a_variable_at_the_surface_with_no_long_term_series():
    rows = analysis_community.rows(analysis_community.check(COMMUNITY))
    assert [row["key"] for row in rows] == ["community_diatoms", "community_flagellates"]
    for row in rows:
        assert row["community"] is True
        assert row["climatology"]["layers"] == ["surface"] and row["seasonal"]["layers"] == ["surface"]
        assert not row["long_term"] and not row["phenology"]


# ---- analyze() ----


@pytest.fixture(scope="module")
def analyzed(tmp_path_factory):
    """analyze() of the community alone, with regions and a station, its report built with
    figure code: (the simulation, the analysis's folder, its results)."""
    root = tmp_path_factory.mktemp("community")
    sim = write_community_simulation(str(root / "sim"))
    regions = str(root / "regions.nc")
    write_analysis_regions(regions)
    out = str(root / "out")
    oceanval.analyze(
        sim_dir=sim, n_dirs_down=1, community=COMMUNITY, subregions=regions, stations=STATIONS,
        out_dir=out, cores=1, view=False, figure_code=True,
    )
    folder = os.path.join(out, analysis.FOLDER)
    return sim, folder, os.path.join(folder, analysis.RESULTS)


class TestAnalyze:
    def test_the_annual_share_is_of_the_means(self, analyzed):
        sim, _, results = analyzed
        saved = ap.load(results)["community"]
        diatoms = shares_of(os.path.join(results, saved["annual"]["community_diatoms"]))
        flagellates = shares_of(os.path.join(results, saved["annual"]["community_flagellates"]))
        assert np.allclose(diatoms, expected_shares(sim), atol=1e-3)
        assert np.allclose(diatoms + flagellates, 100, atol=1e-3)
        assert np.allclose(diatoms, diatom_share(diatoms.shape[-1])[None, :], atol=1e-3)

    def test_each_month_has_its_share(self, analyzed):
        _, _, results = analyzed
        saved = ap.load(results)["community"]
        monthly = shares_of(os.path.join(results, saved["monthly"]["community_diatoms"]))
        assert monthly.shape[0] == 12
        assert np.allclose(monthly, diatom_share(monthly.shape[-1])[None, None, :], atol=1e-3)

    def test_the_dominant_type_is_the_one_with_the_largest_share(self, analyzed):
        _, _, results = analyzed
        saved = ap.load(results)["community"]
        with xr.open_dataset(os.path.join(results, saved["dominant"])) as ds:
            dominant = np.squeeze(ds[analysis_community.DOMINANT].values)
        assert (dominant[:, 0] == 1).all() and (dominant[:, 1:] == 2).all()

    def test_the_mean_seasonal_cycle_is_of_the_domain_each_region_and_station(self, analyzed):
        _, _, results = analyzed
        saved = ap.load(results)["community"]
        assert set(saved["series"]) >= {"seasonal", "regions", "stations"}
        frame = pd.read_csv(os.path.join(results, saved["series"]["seasonal"]))
        assert list(dict.fromkeys(zip(frame.kind, frame.name))) == [
            ("domain", "Full Domain"), ("region", "West"), ("region", "East"), ("station", "North")]
        assert (frame.groupby(["kind", "name"]).month.apply(list) == [list(range(1, 13))] * 4).all()
        assert np.allclose(frame.Diatoms + frame.Flagellates, 100, atol=1e-6)
        # the station is in the second column (-3 degrees east)
        north = frame[frame.kind == "station"]
        assert np.allclose(north.Diatoms, diatom_share(5)[1], atol=1e-3)
        # there are no long-term series of the types
        assert not glob.glob(os.path.join(results, "*community*long_term*"))

    def test_the_series_are_drawn_as_stacked_areas_a_panel_each(self, analyzed):
        _, _, results = analyzed
        drawn = ap.community_series(results, "seasonal")
        assert "stackplot" in drawn.code
        assert titles_of(plt.gcf()) == ["Full Domain", "West", "East", "North"]
        check_series_layout(plt.gcf(), list(TYPES))
        assert sum(drawn.found["domain"].values()) == pytest.approx(100)
        plt.close("all")

    def test_results_saved_with_other_colours_are_drawn_in_the_types_colours(self, analyzed, monkeypatch):
        # results of before 2026-12-03 saved ColorBrewer's Dark2, which colour-blind readers cannot tell apart
        _, _, results = analyzed
        info = ap.load(results)
        for kind in info["community"]["types"]:
            kind["colour"] = "#1b9e77"
        monkeypatch.setattr(ap, "load", lambda _: info)
        for drawn in (ap.community_dominant(results), ap.community_series(results, "seasonal")):
            assert "#1b9e77" not in drawn.code
            assert all(colour in drawn.code for colour in analysis_community.colours(TYPES))
            plt.close("all")

    def test_the_shares_are_mapped_in_viridis_with_the_colour_bar_below(self, analyzed):
        _, _, results = analyzed
        drawn = ap.community_annual(results)
        assert '"viridis"' in drawn.code and 'legend_position="bottom"' in drawn.code
        assert titles_of(plt.gcf())[:2] == ["Diatoms", "Flagellates"]
        check_map_titles_clear(plt.gcf())
        plt.close("all")

    def test_the_monthly_shares_leave_room_for_each_months_title_and_the_bar_below(self, analyzed):
        _, _, results = analyzed
        saved = ap.community(ap.load(results))
        kind = saved["types"][0]
        drawn = ap.community_monthly(results, kind["key"])
        assert 'legend_position="bottom"' in drawn.code and 'set_layout_engine("compressed")' in drawn.code
        assert titles_of(plt.gcf())[:3] == ["Jan", "Feb", "Mar"]
        check_map_titles_clear(plt.gcf())
        # sized with a row for the bar below, the maps as wide as the figure
        path = os.path.join(results, saved["monthly"][kind["key"]])
        size = ap._panel_size(path, int(saved["months"]), bar_rows=1)
        assert f"size = {size}" in drawn.code
        assert list(plt.gcf().get_size_inches()) == pytest.approx(size)
        plt.close("all")

    def test_the_report_has_a_page_and_each_figure_is_drawn_by_its_code(self, analyzed, tmp_path):
        _, folder, results = analyzed
        html = os.path.join(folder, "report", "_build", "html")
        pages = {os.path.basename(page): open(page).read() for page in checks.pages(html)}
        page = next(text for name, text in pages.items() if "community" in name)
        assert "Phytoplankton community composition" in page and "Mean seasonal cycle" in page
        shown = checks.check_every_figure_has_its_code(html, results)
        # the maps of the annual shares and the dominant type, a figure of each type's months, and the seasonal cycle
        assert shown[next(name for name in shown if "community" in name)][0] == 5
        checks.check_the_code_draws_each_figure(html, str(tmp_path / "figures"))


def test_the_info_button_says_what_is_drawn():
    text = " ".join(analysis_examples.EXAMPLES["community"]["maps"]["text"])
    assert "mean seasonal cycle" in text and "dominant type" in text
    assert "long-term" not in text


# ---- compare_simulations() ----


@pytest.fixture(scope="module")
def compared(tmp_path_factory):
    """compare_simulations() of the community of two simulations (the second's flagellates twice the first's),
    with regions and a station, its report built with figure code: (the folder, its results, the simulations)."""
    root = tmp_path_factory.mktemp("community_compare")
    base = write_community_simulation(str(root / "base"))
    more = write_community_simulation(str(root / "more"), scale=2.0)
    regions = str(root / "regions.nc")
    write_analysis_regions(regions)
    out = str(root / "out")
    oceanval.compare_simulations(
        simulations=[{"name": "Base", "sim_dir": base, "n_dirs_down": 1}, {"name": "More", "sim_dir": more, "n_dirs_down": 1}],
        community=COMMUNITY, subregions=regions, stations=STATIONS, out_dir=out, cores=1, view=False, figure_code=True,
    )
    folder = os.path.join(out, sim_compare.FOLDER)
    return folder, os.path.join(folder, sim_compare.RESULTS), ("Base", "More")


class TestCompare:
    def test_each_simulation_has_its_own_shares(self, compared):
        _, results, sims = compared
        info = sim_compare.load(results)
        for sim, scale in zip(sims, (1.0, 2.0)):
            own = info["community"]["sims"][sim]
            path = os.path.join(sp.folder_of(results, info, sim), own["annual"]["community_diatoms"])
            diatoms = shares_of(path)
            assert np.allclose(diatoms, diatom_share(diatoms.shape[-1], scale)[None, :], atol=1e-3)

    def test_the_maps_are_titled_by_type_with_each_simulation_at_the_right_of_its_row(self, compared):
        _, results, sims = compared
        drawn = sp.community_annual(results)
        fig = plt.gcf()
        assert titles_of(fig) == ["Diatoms", "Flagellates"] * 2
        names = [text.get_text() for ax in fig.axes for text in ax.texts]
        assert names == list(sims)
        # one colour bar, below the maps
        maps = [ax for ax in fig.axes if ax.get_title()]
        bars = [ax for ax in fig.axes if ax.get_xlabel() == ap.SHARE_LEGEND]
        assert len(bars) == 1 and bars[0].get_position().y1 < min(ax.get_position().y0 for ax in maps)
        assert '"viridis"' in drawn.code
        check_map_titles_clear(fig)
        plt.close("all")

    def test_the_domains_seasonal_cycle_has_a_panel_for_each_simulation(self, compared):
        _, results, sims = compared
        drawn = sp.community_series(results, "domain")
        assert titles_of(plt.gcf()) == list(sims)
        check_series_layout(plt.gcf(), list(TYPES))
        assert set(drawn.found["domain"]) == set(sims)
        # the second has more flagellates
        assert drawn.found["domain"]["More"]["Flagellates"] > drawn.found["domain"]["Base"]["Flagellates"]
        plt.close("all")

    def test_the_regions_and_stations_have_a_row_each_and_a_column_for_each_simulation(self, compared):
        _, results, sims = compared
        sp.community_series(results, "regions")
        assert titles_of(plt.gcf()) == [f"{region}\n{sim}" for region in ("West", "East") for sim in sims]
        check_series_layout(plt.gcf(), list(TYPES))
        plt.close("all")
        sp.community_series(results, "stations")
        assert titles_of(plt.gcf()) == [f"North\n{sim}" for sim in sims]
        check_series_layout(plt.gcf(), list(TYPES))
        plt.close("all")

    def test_the_seasonal_cycle_comes_before_the_monthly_maps(self, compared, tmp_path):
        folder, results, _ = compared
        html = os.path.join(folder, "report", "_build", "html")
        page = open(next(page for page in checks.pages(html) if "community" in os.path.basename(page))).read()
        assert page.index("Mean seasonal cycle") < page.index("Monthly maps")
        assert "Figure 3</strong>: The share of each type of phytoplankton in their total at the surface (%) over the whole domain" in page
        checks.check_every_figure_has_its_code(html, results)
        checks.check_the_code_draws_each_figure(html, str(tmp_path / "figures"))


# ---- raw FVCOM output ----


def write_fvcom_community(root, scale):
    """test viewer_simulations' FVCOM output with two types of phytoplankton."""
    fvcom_months(root, ((2012, 1), (2012, 2), (2012, 3)))
    for path in sorted(glob.glob(os.path.join(root, "*", "*.nc"))):
        with netCDF4.Dataset(path, "a") as ds:
            lat = ds["lat"][:]
            shape = ds["temp"].shape
            values = {
                "P1_Chl": scale * (1 + (lat - lat.min()) * 5)[None, None, :] * np.ones(shape),
                "P2_Chl": np.full(shape, 0.8),
            }
            for name, value in values.items():
                variable = ds.createVariable(name, "f4", ("time", "siglay", "node"))
                variable[:] = value
                variable.setncatts({"units": "mg Chl m-3", "long_name": f"{name} chlorophyll"})
    return root


def test_raw_fvcom_output_has_its_shares_worked_out_and_mapped_on_its_mesh(tmp_path, monkeypatch):
    first = write_fvcom_community(str(tmp_path / "a"), 1.0)
    second = write_fvcom_community(str(tmp_path / "b"), 0.4)
    community = {"types": TYPES, "start": 2012, "end": 2012}
    monkeypatch.setattr(analysis_report, "InterimBook", no_book([]))
    oceanval.analyze(sim_dir=first, n_dirs_down=1, community=community, out_dir=str(tmp_path / "one"), cores=1, view=False)
    results = os.path.join(str(tmp_path / "one"), analysis.FOLDER, analysis.RESULTS)
    saved = ap.load(results)["community"]
    assert saved["mesh"]
    diatoms = shares_of(os.path.join(results, saved["annual"]["community_diatoms"]))
    flagellates = shares_of(os.path.join(results, saved["annual"]["community_flagellates"]))
    assert np.allclose(diatoms + flagellates, 100, atol=1e-3)
    assert ap.is_mesh_file(os.path.join(results, saved["annual"]["community_diatoms"]))
    assert "mesh_sim_plot" in ap.community_annual(results).code
    plt.close("all")
    dominant = ap.community_dominant(results)
    assert "categorical=True" in dominant.code
    plt.close("all")

    oceanval.compare_simulations(
        simulations=[{"name": "Base", "sim_dir": first, "n_dirs_down": 1}, {"name": "Low", "sim_dir": second, "n_dirs_down": 1}],
        community=community, out_dir=str(tmp_path / "two"), cores=1, view=False,
    )
    results = os.path.join(str(tmp_path / "two"), sim_compare.FOLDER, sim_compare.RESULTS)
    drawn = sp.community_annual(results)
    assert 'legend_position="bottom"' in drawn.code
    fig = plt.gcf()
    assert titles_of(fig) == ["Diatoms", "Flagellates"] * 2
    assert [text.get_text() for ax in fig.axes for text in ax.texts] == ["Base", "Low"]
    plt.close("all")
    assert sp.community_series(results, "domain") is not None
    plt.close("all")
    # no regions or stations were chosen
    assert sp.community_series(results, "regions") is None and sp.community_series(results, "stations") is None


# ---- the window's forms ----


class TestForms:
    def test_ersem_output_starts_with_its_four_types_filled_in(self):
        found = analysis_forms.default_community(["P1_Chl", "P2_Chl", "P3_Chl", "P4_Chl"])
        assert found["ersem"] and len(found["rows"]) == 4 and all(row["filled"] for row in found["rows"])

    def test_other_output_starts_with_two_empty_rows(self):
        found = analysis_forms.default_community(["thetao", "P1_Chl"])
        assert not found["ersem"]
        assert analysis_forms.COMMUNITY_ROWS == 2
        assert found["rows"] == [{"name": "", "model_variable": "", "filled": False}] * 2

    def test_the_rows_are_checked(self):
        available = {"P1_Chl", "P2_Chl"}

        def rows(*pairs):
            return [{"name": name, "model_variable": variable, "filled": False} for name, variable in pairs]

        assert analysis_forms.check_community_rows(rows(("Diatoms", "P1_Chl"), ("", ""), ("Flagellates", "P2_Chl")), available) == (
            {"Diatoms": "P1_Chl", "Flagellates": "P2_Chl"}, {})
        types, errors = analysis_forms.check_community_rows(rows(("Diatoms", "P1_Chl"), ("", "")), available)
        assert types is None and "two types" in errors["form"]
        types, errors = analysis_forms.check_community_rows(rows(("Diatoms", ""), ("", "P2_Chl"), ("Other", "P9_Chl")), available)
        assert set(errors["rows"]) == {0, 1, 2}
        assert set(errors["rows"][0]) == {"model_variable"} and set(errors["rows"][1]) == {"name"}
        assert "not in the simulation" in errors["rows"][2]["model_variable"]
        types, errors = analysis_forms.check_community_rows(rows(("Diatoms", "P1_Chl"), ("diatoms", "P2_Chl")), available)
        assert "has this name already" in errors["rows"][1]["name"]

    def test_the_years_are_checked(self):
        chosen, errors = analysis_forms.check_community_years({"start": "2013", "end": "2014"}, TYPES, (2013, 2014))
        assert chosen == {"types": TYPES, "start": 2013, "end": 2014} and errors == {}
        chosen, errors = analysis_forms.check_community_years({"start": "", "end": "2014"}, TYPES, (2013, 2014))
        assert chosen is None and errors


# ---- the window ----


@pytest.fixture
def app(tmp_path):
    app = App(cwd=str(tmp_path))
    app.start()
    yield app
    app.close()


@pytest.fixture
def runs(app, monkeypatch):
    started = []
    monkeypatch.setattr(app, "start_run", lambda args, label: started.append((args, label)))
    return started


SECTION = {"rows": [{"name": "Diatoms", "model_variable": "P1_Chl"}, {"name": "Flagellates", "model_variable": "P2_Chl"}]}


def analyze_variables(app, tmp_path):
    write_analysis_simulation(str(tmp_path / "sim"), years=(2013, 2014), daily=False)
    post(app, "/api/choose", {"action": "analyze_menu"})
    post(app, "/api/model_type", {"kind": "biogeochemistry"})
    assert post(app, "/api/choose", {"action": "analyze"})[0] == 200
    form = dict(app.analyze_setup_form, simdir="sim", ndown="1")
    assert post(app, "/api/setup", {"form": form}) == (200, {"ok": True})
    wait_for(lambda: app.analyze_found["status"] != "reading")


def script_call(path, function):
    call = ast.parse(open(path).read()).body[-1].value
    assert ast.unparse(call.func) == function
    return {keyword.arg: ast.literal_eval(keyword.value) for keyword in call.keywords}


class TestWindow:
    def test_the_section_is_offered_only_once_added_and_starts_with_two_rows(self, app, tmp_path):
        analyze_variables(app, tmp_path)
        state = get_json(app, "/api/state")[1]["analyze"]
        assert state["community"] is None
        assert [row["name"] for row in state["community_start"]["rows"]] == ["", ""]

    def test_the_section_is_checked_with_the_variables(self, app, tmp_path):
        analyze_variables(app, tmp_path)
        status, reply = post(app, "/api/analyze_variables", {"rows": [], "community": {"rows": SECTION["rows"][:1]}})
        assert status == 400 and "two types" in reply["errors"]["community"]["form"]
        bad = {"rows": [SECTION["rows"][0], {"name": "Flagellates", "model_variable": "P9_Chl"}]}
        status, reply = post(app, "/api/analyze_variables", {"rows": [], "community": bad})
        assert status == 400 and "model_variable" in reply["errors"]["community"]["rows"]["1"]

    def test_the_community_alone_can_be_analyzed_and_is_in_the_script(self, app, tmp_path, runs):
        analyze_variables(app, tmp_path)
        assert post(app, "/api/analyze_variables", {"rows": [], "community": SECTION}) == (200, {"ok": True})
        wait_for(lambda: app.analyze_check is not None and app.analyze_check.status != "running")
        assert post(app, "/api/analyze_files") == (200, {"ok": True})
        state = get_json(app, "/api/state")[1]["analyze"]
        # the types are not variables of the other pop-outs
        assert state["placed"] == []
        assert state["community"]["types"] == TYPES
        assert post(app, "/api/analyze_option", {"kind": "community", "form": {"start": "2014", "end": "2013"}})[0] == 400
        form = {"start": "2013", "end": "2014", "stations": [["North", "-3", "53"]]}
        assert post(app, "/api/analyze_option", {"kind": "community", "form": form}) == (200, {"ok": True})
        assert post(app, "/api/analyze_option", {"kind": "cores", "form": {"cores": "1"}})[0] == 200
        assert post(app, "/api/analyze_run") == (200, {"ok": True})
        given = script_call(os.path.join(app.cwd, "analysis.py"), "oceanval.analyze")
        assert given["community"] == {"types": TYPES, "start": 2013, "end": 2014}
        assert given["stations"] == {"North": [-3.0, 53.0]}
        assert not given.get("variables")

    def test_taking_the_section_away_takes_away_the_choice(self, app, tmp_path):
        analyze_variables(app, tmp_path)
        rows = [{"name": "Temperature", "model_variable": "thetao"}]
        assert post(app, "/api/analyze_variables", {"rows": rows, "community": SECTION})[0] == 200
        wait_for(lambda: app.analyze_check is not None and app.analyze_check.status != "running")
        assert post(app, "/api/analyze_files")[0] == 200
        assert post(app, "/api/analyze_option", {"kind": "community", "form": {"start": "2013", "end": "2014"}})[0] == 200
        assert post(app, "/api/back")[0] == 200
        assert post(app, "/api/back")[0] == 200
        assert post(app, "/api/analyze_variables", {"rows": rows})[0] == 200
        assert app.analyze_community is None and app.analyze_chosen["community"] is None
        assert post(app, "/api/analyze_option", {"kind": "community", "form": {"start": "2013", "end": "2014"}})[0] == 409

    def test_a_comparison_has_the_community_in_its_script(self, app, tmp_path, runs):
        for name in ("base", "more"):
            write_analysis_simulation(str(tmp_path / name), years=(2013, 2014), daily=False)
        post(app, "/api/choose", {"action": "analyze_menu"})
        post(app, "/api/model_type", {"kind": "biogeochemistry"})
        assert post(app, "/api/choose", {"action": "simcompare"}) == (200, {"ok": True})
        rows = [
            {"name": "Base", "simdir": "base", "ndown": "1", "exclude": "", "require": ""},
            {"name": "More", "simdir": "more", "ndown": "1", "exclude": "", "require": ""},
        ]
        assert post(app, "/api/simcompare_sims", {"form": {"rows": rows}}) == (200, {"ok": True})
        wait_for(lambda: app._sc_all_read())
        assert post(app, "/api/simcompare_variables", {"rows": [], "community": SECTION}) == (200, {"ok": True})
        wait_for(lambda: app._sc_checks_done())
        assert post(app, "/api/simcompare_files") == (200, {"ok": True})
        wait_for(lambda: (app.sc_grids or {}).get("status") == "done")
        assert post(app, "/api/simcompare_grids", {"form": {"need": "no"}}) == (200, {"ok": True})
        assert post(app, "/api/analyze_option", {"kind": "community", "form": {"start": "2013", "end": "2014"}}) == (200, {"ok": True})
        assert post(app, "/api/analyze_option", {"kind": "cores", "form": {"cores": "1"}})[0] == 200
        assert post(app, "/api/analyze_option", {"kind": "figure_code", "form": {"choice": "no"}})[0] == 200
        assert post(app, "/api/analyze_run", {"form": {"out_dir": "", "out": "comparison.py"}}) == (200, {"ok": True})
        given = script_call(os.path.join(app.cwd, "comparison.py"), "oceanval.compare_simulations")
        assert given["community"] == {"types": TYPES, "start": 2013, "end": 2014}
        assert not given.get("variables")
