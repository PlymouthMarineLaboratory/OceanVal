"""The simulation monitor's report (oceanval.monitor_report) and its figures
(oceanval.monitor_plots): a summary naming the variables that look to be
running away, a page for each variable, brought up to date as files are read.

The report of one made-up run, with a temperature far past what a sea can
have in its last month, is built once and shared by the tests that read it."""

import html
import os
import re
import shutil
import sys

import nbformat
import pandas as pd
import pytest

from oceanval import figure_labels, sim_monitor, monitor_checks, monitor_plots, monitor_report

sys.path.insert(0, os.path.dirname(__file__))

from test_monitor import DAYS, add_month, daily_path, monthly_path, write_file  # noqa: E402

VARIABLES = {"Temperature": "votemper", "Salinity": "vosaline", "Sea surface height": "zos"}
PAGES = ["001_temperature", "002_salinity", "003_sea_surface_height"]
BANNER = 'class="oceanval-interim-banner"'


def months(count, value=lambda index: float(index), start=2000):
    """count monthly rows as the monitor keeps them, the mean of each given by value."""
    rows = []
    for index in range(count):
        year, month = start + index // 12, index % 12 + 1
        number = value(index)
        rows.append({
            "file": f"{year}{month:02d}.nc", "step": 0, "time": f"{year}-{month:02d}-15T12:00:00",
            "mean": number, "min": number - 5, "max": number + 5, "cells": 100, "nonfinite": 0,
        })
    return monitor_checks.with_times(pd.DataFrame(rows))


def entry(name="Temperature", status=monitor_checks.OK, **more):
    return {"name": name, "key": name.lower().replace(" ", "_"), "status": status, "preset": None, "units": "", **more}


class TestTheTimeAxis:
    def test_years_for_a_long_run(self):
        breaks, labels = monitor_plots.time_axis(1981.04, 2017.96)

        assert all(value == int(value) for value in breaks) and len(breaks) <= 12
        assert labels == [str(int(value)) for value in breaks]
        assert 1981.04 <= breaks[0] and breaks[-1] <= 2017.96

    def test_months_for_the_first_year_with_the_year_said_once(self):
        breaks, labels = monitor_plots.time_axis(2000.04, 2000.96)

        assert labels == ["Jan 2000", "Apr", "Jul", "Oct"]
        assert breaks == pytest.approx([2000.0, 2000.25, 2000.5, 2000.75])

    def test_every_month_of_a_run_just_started(self):
        _, labels = monitor_plots.time_axis(2000.04, 2000.3)

        assert labels == ["Jan 2000", "Feb", "Mar", "Apr"]


class TestTheRunningMean:
    def test_it_is_drawn_at_the_middle_of_its_twelve_months(self):
        rolled = monitor_plots.running_mean(months(36))

        # January to December 2000 are 0 to 11: their mean, 5.5, at the start of July
        assert len(rolled) == 25
        assert (rolled["when"].iloc[0], rolled["mean"].iloc[0]) == (pytest.approx(2000.5), pytest.approx(5.5))
        assert rolled["mean"].iloc[-1] == pytest.approx(29.5)

    def test_none_with_less_than_two_years(self):
        assert len(monitor_plots.running_mean(months(23))) == 0

    def test_daily_output_is_its_monthly_means_first(self):
        frame = months(24)
        twice = pd.concat([frame, frame.assign(mean=frame["mean"] + 2)], ignore_index=True)

        rolled = monitor_plots.running_mean(twice)

        assert rolled["mean"].iloc[0] == pytest.approx(5.5 + 1)


class TestTheFigures:
    def drawn(self, plot):
        import matplotlib.pyplot as plt

        figure = plot.draw()
        plt.close(figure)
        return figure

    def test_the_surface_mean_alone_until_there_are_two_years(self):
        plot = monitor_plots.series_plot(months(12), "Temperature (°C)")

        assert set(plot.data["series"]) == {monitor_plots.EACH_STEP}
        assert self.drawn(plot) is not None

    def test_the_surface_mean_with_its_running_mean(self):
        plot = monitor_plots.series_plot(months(40), "Temperature (°C)")

        assert set(plot.data["series"]) == {monitor_plots.EACH_STEP, monitor_plots.RUNNING_MEAN}
        assert self.drawn(plot) is not None

    def test_a_limit_is_drawn_only_where_the_values_come_near_it(self):
        frame = months(12, lambda index: 10.0 + index)
        # minima of 5 to 16, maxima of 15 to 26
        assert monitor_plots.limits_drawn(frame, (-5.0, 50.0)) == []
        assert monitor_plots.limits_drawn(frame, (4.0, 50.0)) == [{"what": "Minimum", "limit": 4.0}]
        assert monitor_plots.limits_drawn(frame, (4.0, 27.0)) == [
            {"what": "Maximum", "limit": 27.0}, {"what": "Minimum", "limit": 4.0},
        ]
        # a limit passed is drawn too
        assert monitor_plots.limits_drawn(frame, (None, 20.0)) == [{"what": "Maximum", "limit": 20.0}]
        far = monitor_plots.extremes_plot(frame, "Temperature (°C)", (-5.0, 50.0))
        both = monitor_plots.extremes_plot(frame, "Temperature (°C)", (4.0, 27.0))
        assert len(both.layers) == len(far.layers) + 1
        assert self.drawn(both) is not None

    def test_a_variable_with_no_limits(self):
        plot = monitor_plots.extremes_plot(months(3), "Nitrate")

        assert set(plot.data["what"]) == {"Maximum", "Minimum"} and self.drawn(plot) is not None

    def test_the_credible_bounds_are_solid_lines_of_their_own(self):
        frame = months(12, lambda index: 10.0 + index)
        assert monitor_plots.bounds_drawn(None) == []
        assert monitor_plots.bounds_drawn((0.0, 30.0)) == [{"what": "Maximum", "bound": 30.0}, {"what": "Minimum", "bound": 0.0}]

        plain = monitor_plots.extremes_plot(frame, "Temperature (°C)")
        bounded = monitor_plots.extremes_plot(frame, "Temperature (°C)", bounds=(0.0, 30.0))

        assert len(bounded.layers) == len(plain.layers) + 1
        line = bounded.layers[-1]
        assert type(line.geom).__name__ == "geom_hline" and line.geom.aes_params["color"] == monitor_plots.BOUND_COLOUR
        # solid, unlike the physical limits' dashes
        assert "linetype" not in line.geom.aes_params and line.geom.DEFAULT_AES["linetype"] == "solid"
        assert sorted(line._data["bound"]) == [0.0, 30.0]
        assert self.drawn(bounded) is not None

    @pytest.mark.parametrize("column, bound", [("max", 30.0), ("min", 0.0), ("mean", None)])
    def test_the_overview_of_the_extremes_draws_each_variables_bound(self, column, bound):
        bounded = {"origin": "literature", "low": 0.0, "high": 30.0}
        entries = [entry("Temperature", bounds=bounded), entry("Nitrate", bounds={"origin": "off", "low": None, "high": None})]
        frames = {"temperature": months(12), "nitrate": months(12)}

        assert monitor_plots.overview_bounds(entries, column) == ({} if bound is None else {"temperature": bound})
        plot = monitor_plots.overview_plot(entries, frames, column)
        lines = [layer for layer in plot.layers if type(layer.geom).__name__ == "geom_hline"]
        if bound is None:
            assert lines == []
        else:
            assert list(lines[0]._data["bound"]) == [bound] and list(lines[0]._data["panel"]) == ["Temperature"]
            assert self.drawn(plot) is not None

    def test_the_overview_has_a_panel_for_each_variable_read(self):
        entries = [
            entry("Temperature", monitor_checks.RUNNING_AWAY),
            entry("Salinity", monitor_checks.WATCH),
            entry("Nitrate"),
            entry("Oxygen", monitor_checks.WAITING),
        ]
        frames = {"temperature": months(12), "salinity": months(12), "nitrate": months(12), "oxygen": months(1).iloc[:0]}

        plot = monitor_plots.overview_plot(entries, frames)

        assert list(plot.data["panel"].cat.categories) == ["Temperature: running away", "Salinity: watch", "Nitrate"]
        assert self.drawn(plot) is not None

    @pytest.mark.parametrize("column, title", [("max", "Maximum"), ("min", "Minimum")])
    def test_an_overview_of_the_extremes(self, column, title):
        frames = {"temperature": months(12), "nitrate": months(12)}

        plot = monitor_plots.overview_plot([entry("Temperature", monitor_checks.RUNNING_AWAY), entry("Nitrate")], frames, column)

        assert list(plot.data["value"]) == list(frames["temperature"][column]) + list(frames["nitrate"][column])
        assert plot.labels.y == title and self.drawn(plot) is not None

    def test_no_overview_before_anything_is_read(self):
        assert monitor_plots.overview_plot([entry("Oxygen", monitor_checks.WAITING)], {}) is None

    def test_the_overview_grows_with_the_variables(self):
        assert monitor_plots.overview_columns(1) == 1 and monitor_plots.overview_columns(22) == 3
        assert monitor_plots.overview_size(22)[1] > monitor_plots.overview_size(3)[1]
        assert monitor_plots.overview_size(22)[0] == monitor_plots.WIDTH

    def test_an_axis_names_the_variable_as_every_report_does(self):
        known = entry("Temperature", preset="temperature", units="degC")
        own = entry("My tracer", units="mmol/m3")

        assert monitor_plots.label_of(known) == figure_labels.label(figure_labels.name("temperature", "Temperature"), "degC")
        assert monitor_plots.label_of(own) == figure_labels.label(figure_labels.name("My tracer", "My tracer"), "mmol/m3")

    def test_a_table_reads_from_the_left(self):
        made = monitor_plots.table(pd.DataFrame({"Variable": ["Temperature"], "Time steps": ["12"]}), right=["Time steps"]).to_html()

        assert "text-align: left" in made and "text-align: right" in made and "Temperature" in made


class TestTheNote:
    def info(self, **changes):
        found = {
            "updated": "2026-12-11T09:05:00", "state": sim_monitor.WATCHING, "watch": True,
            "variables": [{"latest": "2000-04-15T12:00:00"}, {"latest": "2001-02-28T00:00:00"}, {"latest": None}],
        }
        found.update(changes)
        return found

    def test_it_says_when_and_how_far_the_output_has_got(self):
        text = monitor_report.banner(self.info())

        assert BANNER in text
        assert "brought up to date at 09:05 on 11 December 2026, with the simulation" in text
        assert "output to 28 February 2001." in text
        assert "reload the page" in text

    @pytest.mark.parametrize("changes", [{"watch": False}, {"state": sim_monitor.STOPPED}])
    def test_a_monitor_that_is_not_looking_says_so(self, changes):
        text = monitor_report.banner(self.info(**changes))

        assert "The monitor has stopped" in text and "reload the page" not in text

    def test_before_any_output_is_read(self):
        assert "with no output read yet" in monitor_report.banner(self.info(variables=[{"latest": None}]))


# ---- the report of a made-up run ----


def shown(path):
    """What a run notebook shows: (its text, without tags; how many figures)."""
    text, figures = [], 0
    for cell in nbformat.read(path, as_version=4).cells:
        if cell.cell_type == "markdown":
            text.append(cell.source)
        for output in cell.get("outputs", []):
            assert output.get("output_type") != "error", f"{os.path.basename(path)}: {output.get('ename')}: {output.get('evalue')}"
            data = output.get("data", {})
            figures += "image/png" in data
            for kind in ("text/markdown", "text/html"):
                if kind in data:
                    text.append(html.unescape(re.sub(r"<style.*?</style>|<[^>]+>", " ", data[kind], flags=re.S)))
    return re.sub(r"\s+", " ", " ".join(text)), figures


def read(path):
    with open(path) as file:
        return file.read()


def notebook(folder, page):
    return os.path.join(folder, monitor_report.REPORT, "notebooks", f"{page}.ipynb")


def raw(folder, page):
    return os.path.join(folder, monitor_report.REPORT, "_build", "raw", f"{page}.html")


def page_of(folder, page):
    return os.path.join(folder, monitor_report.REPORT, "_build", "html", "notebooks", f"{page}.html")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """The report of a run of January to April 2000, whose monthly mean
    temperature is 100 degrees too warm in April. Salinity is read from the
    daily files, which are as they should be."""
    root = tmp_path_factory.mktemp("monitor_report")
    sim = str(root / "sim")
    for month in (1, 2, 3):
        add_month(sim, 2000, month)
    write_file(monthly_path(sim, 2000, 4), 2000, 4, (15,), offset=100.0)
    write_file(daily_path(sim, 2000, 4), 2000, 4, DAYS)
    landing = sim_monitor.monitor(
        sim_dir=sim, variables=VARIABLES, files={"Salinity": "1d"}, n_dirs_down=2, cores=2, out_dir=str(root / "out"),
        watch=False, report=True, view=False,
    )
    folder = str(root / "out" / sim_monitor.FOLDER)
    return {"sim": sim, "folder": folder, "landing": landing, "info": sim_monitor.load(folder)}


class TestTheReport:
    def test_where_it_is(self, built):
        folder = built["folder"]

        assert built["landing"] == monitor_report.landing_page(folder) == page_of(folder, monitor_report.LANDING)
        assert os.path.realpath(os.path.join(folder, sim_monitor.REPORT_LINK)) == os.path.realpath(built["landing"])
        for page in [monitor_report.LANDING, *PAGES]:
            assert os.path.exists(page_of(folder, page)), page

    def test_the_statuses_it_is_built_from(self, built):
        statuses = {one["name"]: one["status"] for one in built["info"]["variables"]}

        assert statuses == {
            "Temperature": monitor_checks.RUNNING_AWAY,
            "Salinity": monitor_checks.OK,
            "Sea surface height": monitor_checks.OK,
        }

    def test_the_summary_names_the_variable_running_away(self, built):
        text, figures = shown(notebook(built["folder"], monitor_report.LANDING))

        assert "1 variable looks to be running away: Temperature." in text
        assert f"follows the simulation in `{built['sim']}`" in text
        assert "3 variables are followed" in text and "has output to 15 April 2000" in text

    def test_the_summary_draws_the_surface_means_then_the_maximums_and_minimums(self, built):
        # the user's rule (2026-12-11): the minimum and maximum are in the summary, not only on the variables' pages
        text, figures = shown(notebook(built["folder"], monitor_report.LANDING))

        assert figures == 3
        means, most, least = (text.index(f"Figure {number}") for number in (1, 2, 3))
        assert text.index("Surface means") < means < text.index("Minimum and maximum") < most < least < text.index("The checks")
        assert "The mean of the surface of each variable" in text[means:most]
        assert "The largest value of each variable over every level and grid cell" in text[most:least]
        assert "The smallest value of each variable over every level and grid cell" in text[least:]

    def test_the_summarys_table_has_the_worst_first(self, built):
        text, _ = shown(notebook(built["folder"], monitor_report.LANDING))
        table = text[text.index("What the checks found"):text.index("Table 1:")]
        finding = built["info"]["variables"][0]["findings"][0]["text"]

        assert table.index("Temperature") < table.index("Salinity") < table.index("Sea surface height")
        assert "Running away" in table and table.count("OK") == 2
        assert finding in table and table.count("Nothing.") == 2
        assert "15 April 2000" in table and "7 April 2000" in table

    def test_the_summary_says_how_the_checks_are_made_and_what_was_read(self, built):
        text, _ = shown(notebook(built["folder"], monitor_report.LANDING))

        for check in monitor_checks.CHECKS:
            assert f"{check}." in text, check
        read_from = text[text.index("The output read"):]
        assert "votemper" in read_from and "model_1m_**_**_grid_T.nc" in read_from and "Monthly" in read_from
        assert "model_1d_**_**_grid_T.nc" in read_from and "Daily" in read_from
        assert read_from.count("4 of 4") == 3

    def test_the_page_of_a_variable_running_away(self, built):
        text, figures = shown(notebook(built["folder"], PAGES[0]))
        finding = built["info"]["variables"][0]["findings"][0]["text"]

        assert "Temperature looks to be running away." in text and finding in text
        assert "Temperature is `votemper`" in text and "which hold monthly output" in text
        assert "4 of the 4 finished so far have been read, 4 time steps from 15 January 2000 to 15 April 2000" in text
        assert figures == 2 and "Figure 1" in text and "Figure 2" in text and "Table 1:" in text
        low, high = monitor_checks.LIMITS["temperature"]
        assert f"Maximum above {high:g} from 15 April 2000" in finding
        # the limit it passed is drawn, and said (and the lower one, near beside values of 100 more)
        assert f"The dashed lines are the limits of the physical limits check ({high:g} and {low:g})." in text

    def test_the_credible_bounds_page_lists_them_with_their_sources(self, built):
        text, figures = shown(notebook(built["folder"], monitor_report.BOUNDS_PAGE))

        assert text.startswith("# Credible bounds") and figures == 0
        assert "**Table 1:** The credible bounds of each variable, in the model's units, and where they come from." in text
        for name in ("Temperature", "Salinity", "Sea surface height"):
            assert name in text
        assert "-2.5" in text and "40" in text and "Argo's global range test." in text
        assert "References" in text and "[1] Argo Data Management Team: Argo Quality Control Manual" in text
        # with the summary's figures of the extremes, which draw them
        summary, _ = shown(notebook(built["folder"], monitor_report.LANDING))
        assert "The solid blue line is the variable's credible upper bound (see the Credible bounds page)." in summary
        assert "The solid blue line is the variable's credible lower bound (see the Credible bounds page)." in summary

    def test_the_page_of_a_variable_with_nothing_found(self, built):
        text, figures = shown(notebook(built["folder"], PAGES[1]))

        assert "Nothing was found: Salinity does not look to be running away." in text
        assert "which hold daily output" in text and f"{4 * len(DAYS)} time steps" in text
        assert figures == 2 and "dashed line" not in text
        checks = text[text.index("The checks"):]
        # the credible bounds of salinity are checked too
        assert checks.count("Nothing found") == 4 and checks.count("Needs more output") == 2

    def test_every_page_has_the_note_and_the_way_to_the_others(self, built):
        for page in [monitor_report.LANDING, *PAGES]:
            text = read(page_of(built["folder"], page))
            assert BANNER in text and "output to 15 April 2000" in text, page
            # watch=False: it read what there was and stopped
            assert "The monitor has stopped" in text, page
            for other in [monitor_report.LANDING, *PAGES]:
                assert f"{other}.html" in text, (page, other)
            assert "Gallery view" in text or "ov-view-switch" in text, page


class TestBringingItUpToDate:
    @pytest.fixture
    def folder(self, built, tmp_path):
        """A copy of the report, to change."""
        copy = str(tmp_path / sim_monitor.FOLDER)
        shutil.copytree(built["folder"], copy, symlinks=True)
        return copy

    def test_only_the_pages_of_variables_with_new_time_steps_are_run_again(self, built, folder):
        before = {page: os.stat(raw(folder, page)).st_mtime_ns for page in [monitor_report.LANDING, *PAGES]}
        info = dict(built["info"], updated="2026-12-12T08:00:00")

        landing = monitor_report.build(folder, info, {"temperature"})

        after = {page: os.stat(raw(folder, page)).st_mtime_ns for page in before}
        assert landing == monitor_report.landing_page(folder)
        assert [page for page in before if after[page] != before[page]] == [monitor_report.LANDING, PAGES[0]]
        # but every page's note is the new one
        for page in before:
            assert "brought up to date at 08:00 on 12 December 2026" in read(page_of(folder, page)), page
        shown(notebook(folder, PAGES[0]))

    @pytest.mark.skipif(not hasattr(__import__("psutil").Process(), "num_fds"), reason="no count of open files here")
    def test_building_it_again_and_again_leaves_nothing_open(self, built, folder):
        # a monitor builds its report for days: a kernel client left open at every page
        # ran out of open files ("Too many open files", 2026-12-11)
        import psutil
        import threading

        process = psutil.Process()
        monitor_report.build(folder, built["info"], None)
        files, threads = process.num_fds(), threading.active_count()

        for _ in range(2):
            monitor_report.build(folder, built["info"], None)

        assert process.num_fds() <= files + 3
        assert threading.active_count() <= threads

    def test_a_variable_no_longer_monitored_leaves_the_report(self, built, folder):
        info = dict(built["info"])
        info["variables"] = [one for one in info["variables"] if one["key"] != "temperature"]
        # what the pages read
        sim_monitor._write(os.path.join(folder, sim_monitor.INFO_FILE), __import__("json").dumps(info))

        monitor_report.build(folder, info, set())

        pages = ["001_salinity", "002_sea_surface_height"]
        assert sorted(os.listdir(os.path.dirname(raw(folder, "x")))) == sorted(
            f"{page}.html" for page in [monitor_report.LANDING, monitor_report.BOUNDS_PAGE, *pages]
        )
        for page in pages:
            assert os.path.exists(page_of(folder, page))
        assert not os.path.exists(page_of(folder, PAGES[0])) and not os.path.exists(notebook(folder, PAGES[0]))
        text, _ = shown(notebook(folder, monitor_report.LANDING))
        assert "No variable looks to be running away." in text and "2 variables are followed" in text
        assert "001_temperature" not in read(page_of(folder, monitor_report.LANDING))

    def test_the_note_alone_can_be_written_again(self, built, folder):
        before = {page: os.stat(raw(folder, page)).st_mtime_ns for page in [monitor_report.LANDING, *PAGES]}
        info = dict(built["info"], watch=True, state=sim_monitor.WATCHING)

        monitor_report.bind(folder, info)

        assert before == {page: os.stat(raw(folder, page)).st_mtime_ns for page in before}
        for page in before:
            text = read(page_of(folder, page))
            assert "reload the page to see the latest" in text and "The monitor has stopped" not in text, page
