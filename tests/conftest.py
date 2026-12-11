"""What the test modules share."""

import json
import multiprocessing
import os
import sys

# Python 3.14 starts processes by forkserver on Linux, whose children import nctoolkit with stdin closed (its
# isatty() raises) and whose Manager exits at once: every matchup() fails. fork, the default to 3.13 and so in CI,
# is what OceanVal's matchups are made with. Not on macOS, whose default (spawn) the macOS workflow tests.
if sys.platform.startswith("linux") and multiprocessing.get_start_method(allow_none=True) is None:
    multiprocessing.set_start_method("fork")

# PROJ must not look for grids over the network: where conda's proj-data is missing it is on, and every map
# drawn (here, in the report's kernels and in the figure scripts' Pythons) can wait on a connection
os.environ["PROJ_NETWORK"] = "OFF"

# the tests write their simulations just before reading them, so no file is left out for having changed in the
# last hour (oceanval.unfinished): one that has not been closed still is. tests/test_unfinished.py sets the hour
os.environ.setdefault("OCEANVAL_UNFINISHED_SECONDS", "0")

import pytest


@pytest.fixture
def everything_released(monkeypatch):
    """Every figure and variable in the release, whatever release_figures.csv says: the tests of the window
    and of stratification and dissolved iron test them while the csv hides them (tests/test_release_figures.py
    tests what an N does)."""
    from oceanval import app, release_figures

    table = {name: (kind, "Y") for name, (kind, _) in release_figures._table().items()}
    monkeypatch.setattr(release_figures, "_table", lambda: table)
    monkeypatch.setattr(release_figures, "_variables", lambda: {})
    # the window's report items and built-in datasets are worked out when it is imported
    monkeypatch.setattr(app, "REPORT_ITEMS", app.released_report_items())
    monkeypatch.setattr(app, "BUILTIN_DATASETS", app.builtin_datasets())


def no_book(built):
    """A stand-in for oceanval.analysis_report.InterimBook, which builds the
    report of analyze() and compare_simulations() and takes a minute: no
    page is built, and built is given the info the run saved (analysis.json,
    or comparison.json) once it finishes."""
    from oceanval import analysis, sim_compare

    class NoBook:
        def __init__(self, folder, expected, templates, what="analysis"):
            self.folder = folder
            self.what = what

        def start(self):
            pass

        def add(self, number, entry):
            pass

        def stop(self, now=False):
            pass

        def finish(self):
            name = analysis.INFO_FILE if self.what == "analysis" else sim_compare.INFO_FILE
            with open(os.path.join(self.folder, analysis.RESULTS, name)) as file:
                built.append(json.load(file))
            return os.path.join(self.folder, analysis.REPORT, "landing.html")

    return NoBook


def quietly(run, **arguments):
    """run(**arguments), analyze() or compare_simulations(), with no report
    and no check of the files by `cdo sinfo`: the info the run saved."""
    from oceanval import analysis_report, cdo_check

    built = []
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(analysis_report, "InterimBook", no_book(built))
        patch.setattr(cdo_check, "ENABLED", False)
        run(**arguments)
    return built[0]


# The simulations compare_simulations() is tested with, and analyze() of one
# of them alone with the same options as a comparison of them: each is run
# once in a session, checked as an analysis by tests/test_sim_compare.py's
# TestTheSimulationsOfAComparison, and the same file then checks that the
# simulation's results in the comparison are the same (same_as_analyze). Only
# tests/test_sim_compare.py uses them (and tests/test_sim_plots.py the
# fvcom_comparison), so a CI group with neither file never runs them.


def _compared(tmp_path_factory, name, daily):
    from simulations import B_LATS, B_LONS, COMPARE_YEARS, TREND_A, TREND_B, write_analysis_simulation

    base = tmp_path_factory.mktemp(name)
    a, b = base / "a", base / "b"
    write_analysis_simulation(str(a), years=COMPARE_YEARS, daily=daily, trend=TREND_A)
    write_analysis_simulation(str(b), years=COMPARE_YEARS, daily=daily, trend=TREND_B, lats=B_LATS, lons=B_LONS)
    return str(a), str(b)


@pytest.fixture(scope="session")
def compared_monthly(tmp_path_factory):
    """Two monthly simulations: A on the analysis grid and B on a finer one, which rises faster."""
    return _compared(tmp_path_factory, "compared_monthly", daily=False)


@pytest.fixture(scope="session")
def compared_daily(tmp_path_factory):
    """compared_monthly's simulations, with daily output."""
    return _compared(tmp_path_factory, "compared_daily", daily=True)


def _analysed(tmp_path_factory, name, sim_dir, **arguments):
    """analyze() of sim_dir alone: (its results folder, the info it saved)."""
    import oceanval
    from oceanval import analysis

    out = tmp_path_factory.mktemp(name)
    info = quietly(oceanval.analyze, sim_dir=sim_dir, n_dirs_down=1, out_dir=str(out), view=False, cores=1, **arguments)
    return os.path.join(str(out), analysis.FOLDER, analysis.RESULTS), info


@pytest.fixture(scope="session")
def analysed_monthly_b(compared_monthly, tmp_path_factory):
    """The monthly B alone, with the climatology and long-term series of
    test_sim_compare.py's comparison of the monthly simulations."""
    from simulations import COMPARE_CLIMATOLOGY, COMPARE_LONG_TERM

    return _analysed(
        tmp_path_factory,
        "analysed_monthly_b",
        compared_monthly[1],
        variables={"Temperature": "thetao"},
        climatology=COMPARE_CLIMATOLOGY,
        long_term=COMPARE_LONG_TERM,
    )


@pytest.fixture(scope="session")
def analysed_daily_a(compared_daily, tmp_path_factory):
    """The daily A alone, with every option and a transect of every kind
    (simulations.every_option)."""
    from simulations import every_option

    return _analysed(tmp_path_factory, "analysed_daily_a", compared_daily[0], **every_option())


@pytest.fixture(scope="session")
def compared_fvcom(tmp_path_factory):
    """Two raw FVCOM simulations on one mesh: A, and B, which rises faster."""
    from simulations import TREND_A, TREND_B
    from viewer_simulations import fvcom_months

    base = tmp_path_factory.mktemp("compared_fvcom")
    return (
        fvcom_months(str(base / "a"), trend=TREND_A),
        fvcom_months(str(base / "b"), trend=TREND_B),
    )


@pytest.fixture(scope="session")
def mixed_simulations(tmp_path_factory):
    """FVCOM output (the mesh of viewer_simulations.fvcom_mesh, a file a month) and monthly
    output on a grid of 0.1 degrees over it, whose nodes are the grid's cells: (the FVCOM
    directory, its n_dirs_down, the grid's directory, its n_dirs_down)."""
    import numpy as np
    from simulations import write_analysis_simulation
    from viewer_simulations import fvcom_months

    base = tmp_path_factory.mktemp("mixed_simulations")
    months = ((2012, 1), (2012, 2), (2013, 1), (2013, 2))
    fvcom_dir = fvcom_months(str(base / "mesh"), months=months, trend=2.0)
    write_analysis_simulation(
        str(base / "grid"),
        years=(2012, 2013),
        daily=False,
        lats=[float(x) for x in np.round(np.arange(49.8, 51.25, 0.1), 6)],
        lons=[float(x) for x in np.round(np.arange(-5.2, -3.75, 0.1), 6)],
    )
    return fvcom_dir, 1, str(base / "grid"), 1


@pytest.fixture(scope="session")
def analysed_fvcom_a(compared_fvcom, tmp_path_factory):
    """The FVCOM A alone, with every option (FVCOM_COMPARE_OPTIONS)."""
    from simulations import FVCOM_COMPARE_OPTIONS

    return _analysed(tmp_path_factory, "analysed_fvcom_a", compared_fvcom[0], **FVCOM_COMPARE_OPTIONS)


def fvcom_arguments(sims, **changes):
    """compare_simulations()'s arguments for the FVCOM simulations sims (A, B),
    Base run and Warm run, with every option (FVCOM_COMPARE_OPTIONS)."""
    from simulations import FVCOM_COMPARE_OPTIONS

    a, b = sims
    arguments = dict(
        simulations=[
            {"name": "Base run", "sim_dir": a, "n_dirs_down": 1},
            {"name": "Warm run", "sim_dir": b, "n_dirs_down": 1},
        ],
        view=False,
        cores=1,
        **FVCOM_COMPARE_OPTIONS,
    )
    arguments["variables"] = {name: {"Base run": model, "Warm run": model} for name, model in arguments["variables"].items()}
    arguments.update(changes)
    return arguments


@pytest.fixture(scope="session")
def fvcom_comparison(compared_fvcom, tmp_path_factory):
    """compare_simulations() of the FVCOM simulations with every option, run
    once a session for tests/test_sim_compare.py and tests/test_sim_plots.py:
    (its output directory, the info it saved)."""
    import oceanval

    out = tmp_path_factory.mktemp("fvcom_comparison")
    return out, quietly(oceanval.compare_simulations, **fvcom_arguments(compared_fvcom, out_dir=str(out)))


def same_as_analyze(compared, analysed):
    """The results of a simulation in a comparison (compared, its folder)
    are those of analyze() of it alone (analysed, its results folder): the
    same files, each the same."""
    import pandas as pd
    import xarray as xr
    from oceanval import analysis

    names = sorted(os.listdir(analysed))
    # a comparison also saves each transect's monthly sections, which analyze() does not
    assert sorted(name for name in os.listdir(compared) if not name.endswith("_vertical_monthly.csv")) == names
    # the info last, so that a difference in what was worked out is said first
    for name in sorted(names, key=lambda name: name == analysis.INFO_FILE):
        ours, theirs = os.path.join(compared, name), os.path.join(analysed, name)
        if name.endswith(".nc"):
            with xr.open_dataset(ours) as a, xr.open_dataset(theirs) as b:
                a, b = a.load(), b.load()
            # CDO's and nctoolkit's records of what was run name the folders
            for ds in (a, b):
                for key in [key for key in ds.attrs if key.lower().startswith("history")]:
                    del ds.attrs[key]
            xr.testing.assert_identical(a, b)
        elif name.endswith(".csv"):
            pd.testing.assert_frame_equal(pd.read_csv(ours), pd.read_csv(theirs), check_exact=True)
        elif name == analysis.INFO_FILE:
            with open(ours) as a, open(theirs) as b:
                a, b = json.load(a), json.load(b)
            # when each was run
            a.pop("created"), b.pop("created")

            def without_monthly_sections(node):
                if isinstance(node, dict):
                    return {k: without_monthly_sections(v) for k, v in node.items() if k != "vertical_monthly"}
                if isinstance(node, list):
                    return [without_monthly_sections(v) for v in node]
                return node

            a = without_monthly_sections(a)
            assert a == b, name
        else:
            with open(ours, "rb") as a, open(theirs, "rb") as b:
                assert a.read() == b.read(), name


@pytest.fixture
def no_report(monkeypatch):
    """analyze() and compare_simulations() without their report: the info
    each run saved, in the order they ran."""
    from oceanval import analysis_report

    built = []
    monkeypatch.setattr(analysis_report, "InterimBook", no_book(built))
    return built


HOME_FILES = (".oceanvalcache", ".oceanvaltimes", ".oceanvalrc")


@pytest.fixture(scope="session", autouse=True)
def home_files_untouched(tmp_path_factory):
    """The per-test fixtures below only cover function-scoped setup: a
    module-scoped fixture that runs analyze() or matchup() is set up before
    them and used to write the user's own ~/.oceanvalcache (20 pytest paths
    pushed out the real simulations). These paths hold for the whole session,
    and a session that left its own temporary folder in the user's files
    fails."""
    folder = tmp_path_factory.mktemp("oceanval_home_files")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("OCEANVALCACHE", str(folder / ".oceanvalcache"))
        patch.setenv("OCEANVALTIMES", str(folder / ".oceanvaltimes"))
        patch.setenv("OCEANVALRC", str(folder / ".oceanvalrc"))
        yield
    mine = str(tmp_path_factory.getbasetemp())
    left = []
    for name in HOME_FILES:
        try:
            with open(os.path.join(os.path.expanduser("~"), name)) as file:
                if mine in file.read():
                    left.append("~/" + name)
        except OSError:
            pass
    assert not left, f"the tests wrote to your own {', '.join(left)}"


@pytest.fixture(autouse=True)
def oceanvalrc(tmp_path_factory, monkeypatch):
    """Keep the user's own ~/.oceanvalrc out of the tests, and the tests out of
    it: the global file is one in a directory of the test's own, which the
    processes the oceanval window starts use too. (HOME is not changed, as
    that would hide the browsers and caches the tests use.)"""
    path = tmp_path_factory.mktemp("oceanvalrc") / ".oceanvalrc"
    monkeypatch.setenv("OCEANVALRC", str(path))
    return path


@pytest.fixture(autouse=True)
def oceanvalcache(tmp_path_factory, monkeypatch):
    """Keep the user's own ~/.oceanvalcache out of the tests, and the tests out
    of it, as oceanvalrc does for ~/.oceanvalrc."""
    path = tmp_path_factory.mktemp("oceanvalcache") / ".oceanvalcache"
    monkeypatch.setenv("OCEANVALCACHE", str(path))
    return path


@pytest.fixture(autouse=True)
def history_question_answered(request, monkeypatch):
    """The question every piece of work ends with, whether to add it to the history (see
    oceanval.history_forms), starts as "no" in the tests that are not about it, so a form they
    send without it is still complete. tests/test_previous_work.py tests it as the user meets
    it, with nothing chosen, as does any test marked history_question."""
    if request.node.get_closest_marker("history_question") or request.module.__name__ == "test_previous_work":
        return
    from oceanval import history_forms

    monkeypatch.setattr(history_forms, "DEFAULT_ANSWER", "no")


@pytest.fixture(autouse=True)
def customize_question_answered(request, monkeypatch):
    """The question the report options end with, whether to customize the validation output
    (see oceanval.app.check_customize), starts as "no", a detailed report, in the tests that are
    not about it, so a form they send without it is still complete. A test marked
    customize_question meets it with nothing chosen."""
    if request.node.get_closest_marker("customize_question"):
        return
    from oceanval import app

    monkeypatch.setattr(app, "DEFAULT_CUSTOMIZE", "no")


@pytest.fixture(autouse=True)
def figure_code_question_answered(request, monkeypatch):
    """Whether the report has code to reproduce its figures (see oceanval.app.check_figure_code_box)
    starts as "no" in the tests that are not about it, so a form they send without it is still
    complete. A test marked figure_code_question meets it with nothing chosen."""
    if request.node.get_closest_marker("figure_code_question"):
        return
    from oceanval import app

    monkeypatch.setattr(app, "DEFAULT_FIGURE_CODE", "no")


@pytest.fixture(autouse=True)
def oceanvaltimes(tmp_path_factory, monkeypatch):
    """Keep the user's own ~/.oceanvaltimes (the times of the files the viewer
    has read, see oceanval.viewer_times) out of the tests: each test has a
    cache of its own."""
    path = tmp_path_factory.mktemp("oceanvaltimes") / ".oceanvaltimes"
    monkeypatch.setenv("OCEANVALTIMES", str(path))
    return path


@pytest.fixture(scope="session")
def viewer_simulation(tmp_path_factory):
    """A NEMO-like simulation laid out YYYY/MM/*.nc, two years of monthly
    files of two file types, for the viewer's tests (see viewer_simulations)."""
    from viewer_simulations import nemo_simulation

    return nemo_simulation(str(tmp_path_factory.mktemp("viewer_sim")))


@pytest.fixture(autouse=True)
def check_servers(monkeypatch):
    """Registering checks the THREDDS servers, as it does outside the oceanval
    window, whose matchups turn it off for the rest of their process (see
    oceanval.app_child), which in a test is the test run's."""
    from oceanval import parsers

    monkeypatch.setattr(parsers, "check_servers", True)


@pytest.fixture(autouse=True)
def domain_global(request, monkeypatch):
    """The domain of a simulation (see oceanval.domain_detect) is global, as the
    tests' small models are not looked at: tests/test_domain_detect.py, and
    the tests that mark themselves with real_domain, look; the others patch
    detect again for a domain of their own."""
    from oceanval import domain_detect

    if not request.node.get_closest_marker("real_domain"):
        monkeypatch.setattr(domain_detect, "detect", lambda *args, **kwargs: "global")


@pytest.fixture(autouse=True)
def no_cdo_check(request, monkeypatch):
    """The check of every model file with `cdo sinfo` (see oceanval.cdo_check) is
    turned off, as most tests have no use for it: tests/test_cdo_check.py and the
    tests that mark themselves with cdo_check turn it on, with a cdo of their own."""
    from oceanval import cdo_check

    monkeypatch.setattr(cdo_check, "ENABLED", bool(request.node.get_closest_marker("cdo_check")))


@pytest.fixture
def fake_cdo(tmp_path, monkeypatch):
    """A `cdo` first on the PATH that crashes with a segmentation fault on files
    whose name contains "bad" and says it read any other (a file with "error" in
    its name ends with an error). Returns the list of the paths it was run on, a
    file in the folder the fake keeps (fake_cdo.calls())."""
    folder = tmp_path / "fake_cdo"
    folder.mkdir()
    log = folder / "calls.txt"
    script = folder / "cdo"
    script.write_text(
        "#!/bin/sh\n"
        f'echo "$2" >> {log}\n'
        'case "$2" in\n'
        "  *bad*) kill -SEGV $$ ;;\n"
        "  *error*) echo 'cdo: error' >&2; exit 1 ;;\n"
        "  *slow*) sleep 30 ;;\n"
        "esac\n"
        "echo 'File format: NetCDF'\n"
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")

    class Fake:
        @staticmethod
        def calls():
            return sorted(log.read_text().split()) if log.exists() else []

    return Fake


@pytest.fixture
def browser():
    """A Chromium browser, for the tests that drive a page, which are skipped
    where playwright or Chromium is not installed (as in CI)."""
    sync_api = pytest.importorskip("playwright.sync_api")
    try:
        playwright = sync_api.sync_playwright().start()
    except Exception as error:
        pytest.skip(f"playwright could not start: {error}")
    try:
        chromium = playwright.chromium.launch()
    except Exception as error:
        playwright.stop()
        pytest.skip(f"Chromium is not available: {error}")
    # the question of the history and the first-time Validate intro would cover the page, so each page answers them,
    # unless the test sets window.__keepHistoryQuestion or window.__keepValidateIntro (before it goes to the page)
    new_page = chromium.new_page

    def new_page_dismissing(*args, **kwargs):
        page = new_page(*args, **kwargs)
        page.context.add_init_script(DISMISS_POP_OUTS)
        return page

    chromium.new_page = new_page_dismissing
    yield chromium
    chromium.close()
    playwright.stop()


DISMISS_POP_OUTS = """
document.addEventListener("DOMContentLoaded", () => {
  new MutationObserver(() => {
    // the question of whether to add the work to the history is answered No, unless the test looks at it
    for (const prefix of ["ao", "v", "c", "mo"]) {
      const no = document.getElementById(`${prefix}-history-no`);
      const yes = document.getElementById(`${prefix}-history-yes`);
      if (no && yes && !no.checked && !yes.checked && !window.__keepHistoryQuestion && no.offsetParent !== null) no.click();
    }
    const intro = document.getElementById("validate-intro");
    if (intro && !intro.hidden && !window.__keepValidateIntro) {
      document.getElementById("validate-intro-continue").click();
    }
  }).observe(document.body, { subtree: true, attributes: true, attributeFilter: ["hidden"] });
});
"""



def pytest_configure(config):
    config.addinivalue_line(
        "markers", "customize_question: the test meets the question of whether to customize the validation output with nothing chosen"
    )
    config.addinivalue_line(
        "markers", "figure_code_question: the test meets the question of whether the report has figure code with nothing chosen"
    )
    config.addinivalue_line(
        "markers", "history_question: the test meets the question of whether to add work to the history with nothing chosen"
    )
    config.addinivalue_line(
        "markers", "cdo_check: turns on the check of the model files with `cdo sinfo` (see oceanval.cdo_check)"
    )
    config.addinivalue_line(
        "markers", "real_domain: the test works out the domain of a simulation (see oceanval.domain_detect)"
    )


@pytest.fixture(scope="module", autouse=True)
def own_folder_for_each_file(request):
    """In a CI job (OCEANVAL_CI_GROUP) or under pytest-xdist, each test file runs in a fresh folder of its own, of
    links to everything in the checkout. The tests that write oceanval_matchups/, oceanval_report/ or
    oceanval_results/ in the current folder (and remove them) can then run side by side, and none finds what
    another file left there, whichever job and order tests/ci_split.py packs it into (test_short_simulations read
    another file's matchups when it shared a worker's folder). The checkout's own oceanval_* folders are not
    linked: they are output."""
    if not (os.environ.get("OCEANVAL_CI_GROUP") or os.environ.get("PYTEST_XDIST_WORKER")):
        yield
        return
    import shutil
    import tempfile

    root = str(request.config.rootpath)
    here = os.getcwd()
    folder = tempfile.mkdtemp(prefix="oceanval_file_")
    for name in os.listdir(root):
        if not name.startswith("oceanval_"):
            os.symlink(os.path.join(root, name), os.path.join(folder, name))
    os.chdir(folder)
    try:
        yield
    finally:
        os.chdir(here)
        shutil.rmtree(folder, ignore_errors=True)


def pytest_collection_modifyitems(config, items):
    """In a CI job (OCEANVAL_CI_GROUP=i/N) only the tests of job i of N are kept (tests/ci_split.py), the longest
    units first. The job runs them with pytest-xdist's --dist loadfile, which keeps a file's tests on one worker,
    so a module fixture that runs matchup() or validate() is never run twice in a job. (Not loadgroup: xdist 3.8
    adds its group to a test's _nodeid, which pytest 9 no longer reads, so its groups are lost.)"""
    group = os.environ.get("OCEANVAL_CI_GROUP")
    if not group:
        return
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        import ci_split
    finally:
        sys.path.pop(0)
    job, jobs = ci_split.parse_group(group)
    workers = int(os.environ.get("OCEANVAL_CI_WORKERS", "1"))
    times = ci_split.unit_times([item.nodeid for item in items], ci_split.load())
    packed = ci_split.pack(times, jobs, workers)
    dropped = [item for item in items if packed[ci_split.unit_of(item.nodeid)] != job]
    if dropped:
        config.hook.pytest_deselected(items=dropped)
    # the longest units first, so none is started late; a unit's own tests keep their order
    kept = [item for item in items if packed[ci_split.unit_of(item.nodeid)] == job]
    order = {unit: (-times[unit], unit) for unit in times}
    items[:] = sorted(kept, key=lambda item: order[ci_split.unit_of(item.nodeid)])
