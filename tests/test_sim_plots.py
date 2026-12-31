"""The figures of the simulation comparison report (see oceanval.sim_plots): each
is drawn by running its own code, the script its "Copy code to reproduce figure"
button copies, and that script draws the same figure in a Python of its own, a
colour for each simulation."""

import ast
import io
import os
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.image as mpimg  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import pytest  # noqa: E402
import xarray as xr  # noqa: E402

import oceanval  # noqa: E402
from oceanval import analysis_plots as ap  # noqa: E402
from oceanval import analysis_report, sim_compare  # noqa: E402
from conftest import no_book  # noqa: E402
from figure_code_checks import run_in_parallel  # noqa: E402
from oceanval import sim_plots as sp  # noqa: E402
from simulations import write_analysis_regions, write_analysis_simulation  # noqa: E402

B_LATS = list(np.arange(49.5, 53.6, 0.5))
B_LONS = list(np.arange(-4.5, 0.6, 0.5))
SERIES = {"Temperature": {"start": 2012, "end": 2014, "surface": True, "bottom": True, "water_column": "mean"}}
CASES = ("daily", "grids", "series", "transects", "changes", "fvcom", "short_mixed")


def on(case):
    """Gives a test the case it reads, as a parametrize id, so that tests/ci_split.py runs it in that case's unit:
    the comparison is then made, and its figures drawn, once in one CI job, not again for the file's other tests."""
    return pytest.mark.parametrize("case", [case])


@pytest.fixture(scope="module")
def comparisons(tmp_path_factory, request):
    """A comparison with each kind of figure, without its report: {case: its results directory}. The FVCOM
    one is conftest.fvcom_comparison, which tests/test_sim_compare.py checks."""
    root = tmp_path_factory.mktemp("sim_figures")
    daily = [str(root / f"daily_{name}") for name in "ab"]
    write_analysis_simulation(daily[0], years=(2013, 2014), trend=1.0)
    write_analysis_simulation(daily[1], years=(2013, 2014), trend=2.0, lats=B_LATS, lons=B_LONS)
    # two simulations on different grids, which are not put on one
    grids = [str(root / f"grids_{name}") for name in "ab"]
    write_analysis_simulation(grids[0], years=(2013, 2014), trend=1.0)
    write_analysis_simulation(grids[1], years=(2013, 2014), trend=2.0, lats=B_LATS, lons=B_LONS)
    monthly = [str(root / f"monthly_{name}") for name in "abc"]
    write_analysis_simulation(monthly[0], years=(2012, 2013, 2014), daily=False, trend=1.0, east_west=0.5)
    write_analysis_simulation(monthly[1], years=(2012, 2013, 2014), daily=False, trend=2.0, east_west=0.5)
    write_analysis_simulation(monthly[2], years=(2012, 2013, 2014), daily=False, trend=0.0, east_west=0.25)
    # output of fewer than 12 months: Mar-Aug, and Mar-May
    short = {name: str(root / f"short_{name}") for name in "abc"}
    for name, months in (("a", range(3, 9)), ("b", range(3, 9)), ("c", range(3, 6))):
        write_analysis_simulation(short[name], years=(2013,), daily=False, trend=1.0, east_west=0.5)
        keep_months(short[name], months)
    regions = str(root / "regions.nc")
    write_analysis_regions(regions)

    def sims(paths):
        return [{"name": name, "sim_dir": path, "n_dirs_down": 1} for name, path in zip(("Base run", "Warm run", "Cold run"), paths)]

    years = {"start": 2012, "end": 2014}
    periods = {"historical": {"start": 2012, "end": 2012}, "future": [{"start": 2013, "end": 2013}, {"start": 2014, "end": 2014}]}
    runs = {
        "daily": dict(
            simulations=sims(daily), unify={"baseline": "Base run"},
            variables={"Chlorophyll": "P1_Chl+P2_Chl", "Temperature": "thetao"},
            climatology={
                "Temperature": {"start": 2013, "end": 2014, "surface": True, "bottom": True, "water_column": "mean"},
                "Chlorophyll": {"start": 2013, "end": 2014, "surface": True},
            },
            phenology={"Chlorophyll": {"start": 2013, "end": 2014}}, thickness="e3t",
        ),
        "grids": dict(
            simulations=sims(grids), variables={"Temperature": "thetao"}, thickness="e3t",
            climatology={"Temperature": {"start": 2013, "end": 2014, "surface": True}},
        ),
        "series": dict(
            simulations=sims(monthly), variables={"Temperature": "thetao"}, long_term=SERIES, seasonal=SERIES,
            climatology={"Temperature": {"start": 2012, "end": 2014, "surface": True}},
            thickness="e3t", subregions=regions, stations={"Near": [-3.1, 51.2], "Far": [-0.2, 52.8]},
        ),
        "transects": dict(
            simulations=sims(monthly[:2]), variables={"Temperature": "thetao"}, thickness="e3t",
            unify={"lon": [-4, 0], "lat": [50, 53], "res": 1},
            transects={
                "Temperature": [
                    {"start": [-2.0, 50.0], "end": [-2.0, 53.0], "climatology": years},
                    {"start": [-4.0, 51.0], "end": [0.0, 51.0], "vertical": years, "depth_increment": 1, "max_depth": 6},
                    {"start": [-4.0, 51.0], "end": [0.0, 51.0], "trends": dict(years, how="absolute")},
                    {"start": [-2.0, 50.0], "end": [-2.0, 53.0], "vertical_trends": dict(years, how="absolute_change")},
                ]
            },
        ),
        "changes": dict(
            simulations=sims(monthly), variables={"Temperature": "thetao"}, thickness="e3t",
            map_changes={"Temperature": dict(periods, plot="absolute_changes", change="percentage", surface=True)},
        ),
        # two simulations with the same months, and two without (Mar-Aug and Mar-May): both drawn with their difference
        "short": dict(
            simulations=sims([short["a"], short["b"]]), variables={"Temperature": "thetao"},
            climatology={"Temperature": {"start": 2013, "end": 2013, "surface": True}},
        ),
        "short_mixed": dict(
            simulations=sims([short["a"], short["c"]]), variables={"Temperature": "thetao"},
            climatology={"Temperature": {"start": 2013, "end": 2013, "surface": True}},
        ),
    }
    # each comparison is run when a test first asks for it, so a test pays only for its own case (the
    # first to ask would otherwise be charged for all, and time out)
    class Lazy(dict):
        def __missing__(self, case):
            if case == "fvcom":
                # raw FVCOM output on one mesh, with every analysis: its maps are drawn on the mesh, a panel for each simulation
                fvcom_comparison = request.getfixturevalue("fvcom_comparison")
                self[case] = os.path.join(str(fvcom_comparison[0]), sim_compare.FOLDER, sim_compare.RESULTS)
                return self[case]
            out = str(root / case)
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(analysis_report, "InterimBook", no_book([]))
                oceanval.compare_simulations(out_dir=out, cores=1, view=False, **runs[case])
            self[case] = os.path.join(out, sim_compare.FOLDER, sim_compare.RESULTS)
            return self[case]

    return Lazy()


def keep_months(path, months):
    """Cut each file of a simulation written by write_analysis_simulation down to the months given."""
    for folder in os.listdir(path):
        for name in os.listdir(os.path.join(path, folder)):
            file = os.path.join(path, folder, name)
            with xr.open_dataset(file, decode_times=False) as ds:
                ds = ds.load()
            dates = xr.decode_cf(ds[["time"]])["time"].dt.month.values
            ds.isel(time=np.flatnonzero(np.isin(dates, list(months)))).to_netcdf(file + ".tmp")
            os.replace(file + ".tmp", file)


def figures(results, info):
    """Each figure of a comparison's report: (the function, its arguments)."""
    sims = [sim["name"] for sim in info["simulations"]]
    for variable in info["variables"]:
        key = variable["key"]
        first = variable["sims"][sims[0]]
        if first["climatology"]:
            for layer in first["climatology"]["layers"]:
                yield sp.annual_maps, (key, layer)
                if sp.difference_pair(results, info, variable, layer):
                    # two simulations: one figure of the months, with the difference
                    yield sp.monthly_difference_maps, (key, layer)
                    continue
                for sim in sims:
                    yield sp.monthly_maps, (key, layer, sim)
        if first["map_changes"]:
            for layer in first["map_changes"]["layers"]:
                for sim in sims:
                    yield sp.change_maps, (key, layer, sim)
        if first["phenology"]:
            yield sp.peak_day_maps, (key,)
            yield sp.peak_value_maps, (key,)
            yield sp.daily_cycle, (key,)
        if first["transects"]:
            for line in first["transects"]["lines"]:
                yield sp.transect_map, (key, line["index"])
                for option in line["options"]:
                    yield sp.transect_figure, (key, line["index"], option)
                    if len(sims) == 2:
                        # two simulations: the first minus the second, too
                        yield sp.transect_figure, (key, line["index"], option, True)
        for kind in ("long_term", "seasonal"):
            if first[kind]:
                for layer in first[kind]["layers"]:
                    if kind == "long_term":
                        yield sp.long_term_plot, (key, layer)
                    else:
                        yield sp.seasonal_cycle_regions, (key, layer)
                    yield sp.station_plot, (key, kind, layer)


def pixels(data):
    return mpimg.imread(io.BytesIO(data), format="png")


# every figure is drawn by running its script in a Python of its own, which takes seconds, so each is drawn once
_DRAWN = {}


def draw(function, results, *args):
    """function(results, *args), drawn once in a session: (its Drawn, the figure as a PNG, its layout: the
    figure's width in inches and each axes' (label, left, width) as a fraction of it), or Nones if it drew nothing."""
    key = (results, function.__name__, args)
    if key not in _DRAWN:
        figure = function(results, *args)
        if figure is None:
            _DRAWN[key] = (None, None, None)
        else:
            # the PNG as the figure is shown, first, then where its axes are once it is drawn
            fig = plt.gcf()
            buffer = io.BytesIO()
            fig.savefig(buffer, format="png", bbox_inches="tight")
            fig.canvas.draw()
            layout = (fig.get_size_inches()[0], [(a.get_label(), a.get_position().x0, a.get_position().width) for a in fig.axes])
            plt.close("all")
            _DRAWN[key] = (figure, buffer.getvalue(), layout)
    return _DRAWN[key]


def drawn(function, results, *args):
    """The Drawn of function(results, *args) (see draw)."""
    return draw(function, results, *args)[0]


RUN_EACH = """
import runpy, sys
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
for path in sys.argv[1:]:
    runpy.run_path(path, run_name="__main__")
    plt.close("all")
"""


@pytest.mark.parametrize("case", CASES)
def test_each_figure_is_drawn_by_the_code_it_copies(comparisons, case, tmp_path):
    results = comparisons[case]
    info = sim_compare.load(results)
    drawn, shown, scripts = [], [], []
    for function, args in figures(results, info):
        figure, image, _ = draw(function, results, *args)
        if figure is None:
            assert function is sp.station_plot
            continue
        shown.append(image)
        drawn.append((function.__name__, args, figure))
        path = str(tmp_path / f"figure_{len(scripts)}.py")
        text = ap.script(figure, f"Figure {len(scripts) + 1} on the {case} page")
        assert text.endswith("plt.show()\n")
        with open(path, "w") as file:
            file.write(text.replace("plt.show()\n", f'plt.gcf().savefig({path[:-3] + ".png"!r}, bbox_inches="tight")\n'))
        scripts.append(path)
    assert drawn
    other = tmp_path / "elsewhere"
    other.mkdir()
    package = os.path.dirname(os.path.dirname(os.path.abspath(oceanval.__file__)))
    path = os.pathsep.join(x for x in (package, os.environ.get("PYTHONPATH")) if x)
    run = run_in_parallel(
        [sys.executable, "-c", RUN_EACH], scripts, cwd=str(other), env=dict(os.environ, MPLBACKEND="Agg", PYTHONPATH=path),
    )
    assert run.returncode == 0, run.stderr[-3000:]
    for (name, args, figure), image, script in zip(drawn, shown, scripts):
        alone = open(script[:-3] + ".png", "rb").read()
        assert np.array_equal(pixels(alone), pixels(image)), f"{name}{args} is not drawn as its code draws it"
        ast.parse(figure.code)
        assert "../" not in figure.code
        # the maps of one simulation at a time are those of its analysis, on the scale all share
        if name in ("monthly_maps", "change_maps", "transect_map"):
            assert figure.about.startswith("the OceanVal analysis of ")
        else:
            assert figure.about.startswith("the OceanVal comparison of Base run, ")
        # the figures of every simulation put each in its colour
        if name in ("long_term_plot", "seasonal_cycle_regions", "station_plot", "daily_cycle"):
            for sim, colour in info["colours"].items():
                if sim in figure.code:
                    assert colour in figure.code


@on("series")
def test_every_simulation_has_its_own_colour(comparisons, case):
    info = sim_compare.load(comparisons[case])
    assert list(info["colours"]) == ["Base run", "Warm run", "Cold run"]
    assert len(set(info["colours"].values())) == 3
    figure = drawn(sp.long_term_plot, comparisons[case], "temperature", "surface")
    plt.close("all")
    for colour in info["colours"].values():
        assert colour in figure.code


@on("series")
def test_a_panel_for_the_domain_and_each_region(comparisons, case):
    results = comparisons[case]
    figure = drawn(sp.long_term_plot, results, "temperature", "surface")
    plt.close("all")
    assert figure.found == {"regions": 2}
    assert 'panels = ["Full Domain", ' in figure.code
    stations = drawn(sp.station_plot, results, "temperature", "seasonal", "surface")
    assert stations.found == {"names": ["Near", "Far"]}
    assert not hasattr(sp, "seasonal_series_plot")
    assert 'cycle = frame.groupby(["simulation", "kind", "name", "month"]' in stations.code
    plt.close("all")
    cycle = drawn(sp.seasonal_cycle_regions, results, "temperature", "bottom")
    plt.close("all")
    assert set(cycle.found["means"]) == {"Base run", "Warm run", "Cold run"}
    assert sorted(cycle.found["means"]["Warm run"]) == list(range(1, 13))


@on("daily")
def test_the_maps_of_the_simulations_share_a_scale(comparisons, case):
    # two simulations: both on one scale, and the differences on another
    results = comparisons[case]
    figure = drawn(sp.annual_maps, results, "temperature", "surface")
    plt.close("all")
    assert "the colour scale the simulations share" in figure.code
    for sim in ("Base run", "Warm run"):
        assert f'"{sim}"' in figure.code
    # every month of the figure of the months has the same one
    monthly = drawn(sp.monthly_difference_maps, results, "temperature", "surface")
    plt.close("all")
    assert "the colour scale the simulations share" in monthly.code


@on("series")
def test_the_maps_of_each_simulations_months_share_a_scale(comparisons, case):
    # more than two simulations: the maps of each simulation's months are on the one scale all share
    series = comparisons[case]
    one = drawn(sp.monthly_maps, series, "temperature", "surface", "Base run").code
    other = drawn(sp.monthly_maps, series, "temperature", "surface", "Warm run").code
    plt.close("all")
    assert [line for line in one.splitlines() if line.startswith("limits = ")] == [
        line for line in other.splitlines() if line.startswith("limits = ")
    ]


@pytest.mark.parametrize("case, months", [("short", (6, 6)), ("short_mixed", (6, 3))])
def test_the_annual_mean_is_mapped_from_fewer_than_12_months(comparisons, case, months):
    # output of only some months of the year still has its annual mean mapped, the mean of the months it has
    results = comparisons[case]
    info = sim_compare.load(results)
    variable = sp.entry(info, "temperature")
    saved = [variable["sims"][sim]["climatology"]["layers"]["surface"] for sim in ("Base run", "Warm run")]
    assert tuple(layer["months"] for layer in saved) == months
    for sim, layer in zip(("Base run", "Warm run"), saved):
        folder = sp.folder_of(results, info, sim)
        with xr.open_dataset(os.path.join(folder, layer["annual"]), decode_times=False) as ds:
            assert ds.sizes["time"] == 1
            # thetao at the surface is its level's value plus the month, so the mean of the months it has
            west = float(ds["temperature"].isel(time=0, lat=0, lon=2))
        with xr.open_dataset(os.path.join(folder, layer["monthly"]), decode_times=False) as ds:
            assert west == pytest.approx(float(ds["temperature"].isel(lat=0, lon=2).mean()), abs=1e-4)
    figure, image, _ = draw(sp.annual_maps, results, "temperature", "surface")
    assert figure is not None and image
    # two simulations are drawn with their difference whether or not they have the same months
    assert sp.has_difference(results, "temperature", "surface") is True
    for sim in ("Base run", "Warm run"):
        assert f'"{sim}"' in figure.code


@on("short_mixed")
def test_simulations_without_the_same_months_are_differenced_over_the_months_both_have(comparisons, case):
    # Base run has Mar-Aug and Warm run Mar-May: the annual maps and their difference are of Mar-May
    results = comparisons[case]
    info = sim_compare.load(results)
    variable = sp.entry(info, "temperature")
    found = {"Base run": [3, 4, 5, 6, 7, 8], "Warm run": [3, 4, 5]}
    annual = drawn(sp.annual_maps, results, "temperature", "surface")
    assert annual.found["pair"] == ["Base run", "Warm run"]
    assert annual.found["months"] == found and annual.found["common_months"] == [3, 4, 5]
    assert parsed(annual.code, "months_in_common") == [3, 4, 5]
    assert "ds_first.subset(months=months_in_common)" in annual.code and "ds_first.tmean()" in annual.code
    # each map is the mean of Mar-May of its monthly means, and the two simulations' output is the same
    pair, paths = sp._pair_files(results, info, variable, "surface", "monthly")
    first, second, difference = sp._pair_maps(paths, "temperature", info.get("same_grid") is not True, [3, 4, 5], annual=True)
    for values, path in zip((first, second), paths):
        with xr.open_dataset(path) as ds:
            expected = ds["temperature"].sel(time=ds["time"].dt.month.isin([3, 4, 5])).mean("time").values
        assert np.allclose(np.squeeze(values), np.squeeze(expected), equal_nan=True, atol=1e-4)
    assert np.nanmax(np.abs(difference)) < 1e-4
    text = oceanval.sim_report.months_text(annual.found)
    assert "Warm run has output for March, April and May" in text and "mean of the months both have, March, April and May" in text

    # the months are Mar-Aug: Warm run's Jun-Aug, and their difference, are blank
    monthly = drawn(sp.monthly_difference_maps, results, "temperature", "surface")
    plt.close("all")
    assert parsed(monthly.code, "months") == [3, 4, 5, 6, 7, 8]
    assert parsed(monthly.code, "has") == [[3, 4, 5, 6, 7, 8], [3, 4, 5], [3, 4, 5]]
    assert '"No output"' in monthly.code and "ds_first_common.subset(months=months_in_common)" in monthly.code
    assert monthly.found["common_months"] == [3, 4, 5]
    assert "A blank map" in oceanval.sim_report.months_text(monthly.found, monthly=True)
    assert draw(sp.monthly_difference_maps, results, "temperature", "surface")[1]


@pytest.mark.parametrize(
    "first, second, common",
    [([3, 4, 5], [9, 10, 11], None), ([3, 4, 5], [4, 5, 6], [4, 5]), (list(range(1, 13)), list(range(1, 13)), list(range(1, 13)))],
    # ids that start with the case they read, so they run in its unit (tests/ci_split.py)
    ids=["short-none", "short-some", "short-all"],
)
def test_a_pair_is_drawn_with_its_difference_only_with_a_month_in_common(comparisons, monkeypatch, first, second, common):
    # the months are compared, not how many there are: Mar-May and Sep-Nov have none in common
    results = comparisons["short"]
    info = sim_compare.load(results)
    variable = sp.entry(info, "temperature")
    months = {"Base run": first, "Warm run": second}
    monkeypatch.setattr(sp, "_layer_months", lambda results_dir, info, variable, sim, layer: months[sim])
    assert sp.pair_months(results, info, variable, "surface")["common"] == (common or [])
    assert sp.difference_pair(results, info, variable, "surface") == (None if common is None else ("Base run", "Warm run"))
    assert oceanval.sim_report.months_text({"common_months": None}) == ""


@on("daily")
def test_the_maps_of_a_pair_are_5_mm_apart(comparisons, case):
    results = comparisons[case]
    for function in (sp.annual_maps, sp.monthly_difference_maps):
        _, _, (width, axes) = draw(function, results, "temperature", "surface")
        maps = [(x0, w) for label, x0, w in axes if label != "<colorbar>" and w > 0.05]
        starts = sorted({round(x0 * width, 2) for x0, _ in maps})
        map_width = max(w for _, w in maps) * width
        for left, right in zip(starts, starts[1:]):
            # a map that is a little narrower than the others (its cells with values differ) sits in the middle of its place
            assert -0.03 < (right - left - map_width) - sp.GAP < 0.1
    assert abs(sp.GAP * 25.4 - 5) < 0.1


@on("daily")
def test_the_peaks_are_found_for_each_simulation(comparisons, case):
    cycle = drawn(sp.daily_cycle, comparisons[case], "chlorophyll")
    plt.close("all")
    assert set(cycle.found["peaks"]) == {"Base run", "Warm run"} == set(cycle.found["methods"])
    for peak in cycle.found["peaks"].values():
        assert 1 <= peak["day"] <= 366 and ap.day_text(peak["month_day"])


def parsed(code, name):
    """The value of the line `name = ...` of a script."""
    line = next(x for x in code.splitlines() if x.startswith(f"{name} = "))
    return ast.literal_eval(line[len(name) + 3:])


@on("daily")
def test_two_simulations_are_drawn_with_their_difference(comparisons, case):
    results = comparisons[case]
    info = sim_compare.load(results)
    variable = sp.entry(info, "temperature")
    assert sp.difference_pair(results, info, variable, "surface") == ("Base run", "Warm run")
    assert sp.has_difference(results, "temperature", "surface")
    for figure in (drawn(sp.annual_maps, results, "temperature", "surface"), drawn(sp.monthly_difference_maps, results, "temperature", "surface")):
        plt.close("all")
        assert figure.found["pair"] == ["Base run", "Warm run"]
        assert "Base run minus Warm run" in figure.code
        assert 'ds_difference.subtract(ds_on_first)' in figure.code
        # the simulations are on one grid, so nothing is regridded for the difference
        assert figure.found["difference_regridded"] is False and ".regrid(" not in figure.code
        low, high = parsed(figure.code, "difference_limits")
        assert low == -high and high > 0
        assert parsed(figure.code, "limits")[0] < parsed(figure.code, "limits")[1]
    # the months are rows of the first simulation, the second and the difference, named to the right
    monthly = drawn(sp.monthly_difference_maps, results, "temperature", "surface")
    plt.close("all")
    assert parsed(monthly.code, "rows") == ["Base run", "Warm run", "Base run minus Warm run"]
    assert "rotation=270" in monthly.code


@on("daily")
def test_the_difference_is_the_first_minus_the_second(comparisons, case):
    import xarray as xr

    results = comparisons[case]
    info = sim_compare.load(results)
    variable = sp.entry(info, "temperature")
    pair, paths = sp._pair_files(results, info, variable, "surface", "annual")
    values = sp._difference_values(paths, "temperature", False)
    with xr.open_dataset(paths[0]) as one, xr.open_dataset(paths[1]) as other:
        expected = np.asarray(one["temperature"].values, dtype="float64") - np.asarray(other["temperature"].values, dtype="float64")
    assert np.allclose(np.squeeze(values), np.squeeze(expected), equal_nan=True)
    assert np.nanmean(values) < 0  # the warm run is the second


@on("grids")
def test_the_second_is_regridded_to_the_first_if_they_are_on_different_grids(comparisons, case):
    results = comparisons[case]
    info = sim_compare.load(results)
    assert info["same_grid"] is False
    for figure in (drawn(sp.annual_maps, results, "temperature", "surface"), drawn(sp.monthly_difference_maps, results, "temperature", "surface")):
        plt.close("all")
        assert figure.found["difference_regridded"] is True
        assert "ds_on_first.regrid(grid=" in figure.code
    assert "regridded" in oceanval.sim_report.difference_text(figure.found)


@on("series")
def test_three_simulations_are_drawn_as_before(comparisons, case):
    results = comparisons[case]
    info = sim_compare.load(results)
    variable = sp.entry(info, "temperature")
    assert len(info["simulations"]) == 3
    assert sp.difference_pair(results, info, variable, "surface") is None
    figure = drawn(sp.annual_maps, results, "temperature", "surface")
    plt.close("all")
    assert figure.found == {} and "minus" not in figure.code
    assert drawn(sp.monthly_maps, results, "temperature", "surface", "Cold run").code
    plt.close("all")


@on("fvcom")
def test_raw_fvcom_output_is_drawn_on_its_mesh_without_a_difference(comparisons, case):
    results = comparisons[case]
    info = sim_compare.load(results)
    assert not sp.has_difference(results, "temperature", "surface")


class TestTransectDifference:
    """The first simulation's transect minus the second's, when their depths are not the same."""

    def test_depths_that_differ_are_interpolated_onto_the_firsts(self):
        positions = [50.0, 51.0]
        first = pd.DataFrame(
            [(p, d, 10.0 + d) for p in positions for d in (1.0, 2.0, 3.0)], columns=["position", "depth", "value"]
        )
        # a different depth axis, and one that stops sooner: the sea floor of the second is shallower
        second = pd.DataFrame(
            [(p, d, 8.0 + d) for p in positions for d in (0.5, 1.5, 2.5)], columns=["position", "depth", "value"]
        )
        both = sp.on_first_grid(first, second)
        assert both is not None
        # (10 + d) - (8 + d) = 2 wherever both have values; at depth 3 the second has none
        assert set(both.depth) == {1.0, 2.0} and np.allclose(both.value, 2.0)

    def test_months_are_kept_apart(self):
        rows = [(50.0, 1.0, month, 10.0 * month) for month in (1, 2)]
        first = pd.DataFrame(rows, columns=["position", "depth", "month", "value"])
        second = first.assign(value=first.value - 1)
        both = sp.on_first_grid(first, second)
        assert sorted(both.month) == [1, 2] and np.allclose(both.value, 1.0)

    def test_a_surface_line_is_interpolated_along_the_position(self):
        first = pd.DataFrame({"position": [50.0, 51.0, 52.0], "value": [3.0, 4.0, 5.0]})
        second = pd.DataFrame({"position": [50.5, 51.5], "value": [1.0, 2.0]})
        both = sp.on_first_grid(first, second)
        assert list(both.position) == [51.0] and np.allclose(both.value, 4.0 - 1.5)

    def test_nothing_in_common_is_none(self):
        first = pd.DataFrame({"position": [50.0], "depth": [1.0], "value": [1.0]})
        second = pd.DataFrame({"position": [70.0], "depth": [1.0], "value": [1.0]})
        assert sp.on_first_grid(first, second) is None
