"""Model output with "-" in its variables' names (NEMO/SI3's siconc-t), which CDO's expr reads as a minus sign: the right
variable is read, and the user sees the name their files use, in matchup, Analyze, Compare simulations, the monitor and the
app's steps (see oceanval.model_expr, whose own reading of them is checked in test_model_expr.py). What is expected is
read from the files with netCDF4, on its own."""

import datetime
import glob
import os
import pickle

import netCDF4
import numpy as np
import pandas as pd
import pytest

import oceanval
from oceanval import analysis, analysis_forms, monitor_forms, pattern_checks, sim_compare_forms, units
from oceanval.create_recipes import _as_text, _unknown_variables, contents_mapping, model_variable_problem
from test_app import get_json, leftover_dir, post, wait_for  # noqa: F401 (leftover_dir is autouse)

LON, LAT = -5 + 0.5 * np.arange(16), 50 + 0.5 * np.arange(14)
DEPTHS = np.array([5.0, 15.0, 30.0])
# "siconc-t" and "siconc_t" are two variables, "ta-tb" can only be a subtraction, and "temp-w" has levels
FLAT = {"siconc-t": 0.0, "siconc_t": 50.0, "ta": 20.0, "tb": 5.0}


def write(path, names, year=2000, levels=(), long_names=None):
    """A month's daily file of the variables names ({name: the value it is about}), those of levels with depths."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    month = int(os.path.basename(path).split("_")[1][4:6])
    rng = np.random.default_rng(month)
    first = datetime.date(year, 1, 1)
    days = (datetime.date(year + month // 12, month % 12 + 1, 1) - datetime.date(year, month, 1)).days
    with netCDF4.Dataset(path, "w") as ds:
        for name, values, about in (
            ("depth", DEPTHS, {"units": "m", "positive": "down", "axis": "Z", "standard_name": "depth"}),
            ("lat", LAT, {"units": "degrees_north", "standard_name": "latitude", "axis": "Y"}),
            ("lon", LON, {"units": "degrees_east", "standard_name": "longitude", "axis": "X"}),
        ):
            ds.createDimension(name, len(values))
            ds.createVariable(name, "f8", (name,))[:] = values
            ds[name].setncatts(about)
        ds.createDimension("time", None)
        time = ds.createVariable("time", "f8", ("time",))
        time.setncatts({"units": f"days since {year}-01-01", "calendar": "standard", "standard_name": "time", "axis": "T"})
        start = (datetime.date(year, month, 1) - first).days
        time[:] = np.arange(start, start + days) + 0.5
        for name, about in names.items():
            dims = ("time", "depth", "lat", "lon") if name in levels else ("time", "lat", "lon")
            shape = [days] + [len(ds.dimensions[dim]) for dim in dims[1:]]
            variable = ds.createVariable(name, "f4", dims, fill_value=1e20)
            variable.setncatts({"units": "1", "long_name": (long_names or {}).get(name, f"what {name} is")})
            variable[:] = about + month / 12 + rng.random(shape)


def read(folder, name, month=None):
    """name in the simulation at folder, every time step of month (or of the year)."""
    paths = sorted(glob.glob(f"{folder}/ocean_2000{'*' if month is None else f'{month:02d}'}.nc"))
    parts = []
    for path in paths:
        with netCDF4.Dataset(path) as ds:
            parts.append(np.asarray(ds[name][:], dtype="float64"))
    return np.concatenate(parts)


def monthly(folder, work):
    """The mean of each month of work (a function of read's name and month)."""
    return np.stack([work(lambda name, month=month: read(folder, name, month)).mean(axis=0) for month in range(1, 13)])


@pytest.fixture(scope="module")
def simulation(tmp_path_factory):
    folder = tmp_path_factory.mktemp("hyphens") / "sim"
    for month in range(1, 13):
        write(str(folder / f"ocean_2000{month:02d}.nc"), {**FLAT, "temp-w": 10.0}, levels=("temp-w",))
    return str(folder)


# the matchups' variables: {name: (model variable, what it should be, worked out with numpy)}
SURFACE = {
    "ice": ("siconc-t", lambda get: get("siconc-t")),
    "other": ("siconc_t", lambda get: get("siconc_t")),
    "both": ("siconc-t + siconc_t", lambda get: get("siconc-t") + get("siconc_t")),
    "percent": ("siconc-t*100-siconc_t", lambda get: get("siconc-t") * 100 - get("siconc_t")),
    "minus": ("ta - tb", lambda get: get("ta") - get("tb")),
}


class TestMatchup:
    @pytest.fixture(scope="class")
    def matched(self, simulation, tmp_path_factory):
        """Point and gridded matchups of SURFACE and of temp-w through the water column, and what was printed."""
        import contextlib
        import io

        root = tmp_path_factory.mktemp("matched")
        rng = np.random.default_rng(0)
        # at the middle of cells, away from the edges, where the model's value is a cell's
        rows = pd.DataFrame({
            "j": rng.integers(3, len(LAT) - 3, 40), "i": rng.integers(3, len(LON) - 3, 40), "year": 2000,
            "month": rng.integers(1, 13, 40), "day": rng.integers(1, 28, 40), "k": rng.integers(0, 3, 40),
        }).drop_duplicates(["j", "i", "month", "day"])
        rows = rows.assign(lon=LON[rows.i], lat=LAT[rows.j], depth=DEPTHS[rows.k], observation=1.0)
        columns = ["lon", "lat", "year", "month", "day", "observation"]
        for name in ("flat", "deep"):
            os.makedirs(root / name)
        rows[columns].to_csv(root / "flat" / "obs.csv", index=False)
        rows[columns + ["depth"]].to_csv(root / "deep" / "obs.csv", index=False)
        with netCDF4.Dataset(root / "grid.nc", "w") as ds:
            for name, values, unit in (("time", (np.arange(12) * 30.4 + 15), "days since 2000-01-01"), ("depth", DEPTHS, "m"),
                                       ("lat", LAT, "degrees_north"), ("lon", LON, "degrees_east")):
                ds.createDimension(name, len(values))
                ds.createVariable(name, "f8", (name,))[:] = values
                ds[name].units = unit
            ds["depth"].positive = "down"
            ds.createVariable("flat", "f4", ("time", "lat", "lon"))[:] = 1
            ds.createVariable("deep", "f4", ("time", "depth", "lat", "lon"))[:] = 1
        oceanval.reset()
        years = {"start": 2000, "end": 2000}
        for name, (model_variable, _) in SURFACE.items():
            oceanval.add_point_comparison(name=name, source="pts", model_variable=model_variable, obs_path=str(root / "flat"), **years)
            oceanval.add_gridded_comparison(name=name, source="grd", model_variable=model_variable, obs_path=str(root / "grid.nc"),
                                            obs_variable="flat", climatology=False, **years)
        oceanval.add_point_comparison(name="temp", source="pts", model_variable="temp-w", obs_path=str(root / "deep"), vertical=True, **years)
        oceanval.add_gridded_comparison(name="temp", source="grd", model_variable="temp-w", obs_path=str(root / "grid.nc"),
                                        obs_variable="deep", climatology=False, vertical=True, **years)
        said = io.StringIO()
        try:
            with contextlib.redirect_stdout(said):
                oceanval.matchup(sim_dir=simulation, start=2000, end=2000, n_dirs_down=0, ask=False, cores=1, thickness="z_level",
                                 out_dir=str(root), skip_unfinished=False, data_store=False)
        finally:
            oceanval.reset()
        return root, rows, said.getvalue()

    @pytest.mark.parametrize("name", list(SURFACE))
    def test_the_points_are_of_the_right_variable(self, simulation, matched, name):
        root, rows, _ = matched
        found = pd.read_csv(root / f"oceanval_matchups/point/surface/{name}/pts/pts_surface_{name}.csv")
        both = rows.merge(found.round({"lon": 3, "lat": 3}), on=["lon", "lat", "year", "month", "day"])
        assert len(both) == len(rows)
        for row in both.itertuples():
            wanted = SURFACE[name][1](lambda which, month=row.month: read(simulation, which, month))
            assert row.model == pytest.approx(wanted[row.day - 1, row.j, row.i], abs=2e-3)

    def test_the_points_through_the_water_column_are_too(self, simulation, matched):
        root, rows, _ = matched
        found = pd.read_csv(root / "oceanval_matchups/point/all/temp/pts/pts_all_temp.csv")
        both = rows.merge(found.round({"lon": 3, "lat": 3, "depth": 3}), on=["lon", "lat", "year", "month", "day", "depth"])
        assert len(both) > 20
        for row in both.itertuples():
            assert row.model == pytest.approx(read(simulation, "temp-w", row.month)[row.day - 1, row.k, row.j, row.i], abs=2e-3)

    @pytest.mark.parametrize("name", list(SURFACE))
    def test_the_grids_are_of_the_right_variable(self, simulation, matched, name):
        root, _, _ = matched
        with netCDF4.Dataset(root / f"oceanval_matchups/gridded/{name}/grd_{name}_surface.nc") as ds:
            model = np.ma.filled(ds["model"][:], np.nan).reshape(12, *ds["model"].shape[-2:])
            j, i = np.searchsorted(LAT, ds["lat"][:] - 0.01), np.searchsorted(LON, ds["lon"][:] - 0.01)
        wanted = monthly(simulation, SURFACE[name][1])[:, j][:, :, i]
        assert np.isfinite(model).mean() > 0.5
        assert np.nanmax(np.abs(model - wanted)) < 2e-3

    def test_the_names_shown_are_those_of_the_files(self, matched):
        root, _, said = matched
        mapping = pd.read_csv(root / "oceanval_matchups/mapping.csv").set_index("variable").model_variable
        assert mapping["ice"] == "siconc-t" and mapping["percent"] == "siconc-t*100-siconc_t"
        assert '"siconc-t"' not in said and "siconc-t" in said and "__ov" not in said
        with open(root / "oceanval_matchups/point/surface/ice/pts/matchup_dict.pkl", "rb") as f:
            assert pickle.load(f)["model_variable"] == "siconc-t"

    def test_a_name_that_could_be_either_stops_it_saying_so(self, tmp_path):
        for month in (1, 2):
            write(str(tmp_path / "one" / f"ocean_2000{month:02d}.nc"), {"a-b": 1.0, "a": 5.0, "b": 9.0})
            # each reading in files of its own
            write(str(tmp_path / "two" / f"ocean_2000{month:02d}.nc"), {"a-b": 1.0})
            write(str(tmp_path / "two" / f"other_2000{month:02d}.nc"), {"a": 5.0, "b": 9.0})
        os.makedirs(tmp_path / "obs")
        pd.DataFrame({"lon": [0.0], "lat": [52.0], "year": [2000], "month": [1], "day": [5], "observation": [1.0]}).to_csv(
            tmp_path / "obs" / "obs.csv", index=False)
        for sim in ("one", "two"):
            oceanval.reset()
            oceanval.add_point_comparison(name="ice", source="pts", model_variable="a - b", obs_path=str(tmp_path / "obs"),
                                          start=2000, end=2000)
            try:
                with pytest.raises(ValueError, match="could be the variable of that name or a calculation"):
                    oceanval.matchup(sim_dir=str(tmp_path / sim), start=2000, end=2000, n_dirs_down=0, ask=False, cores=1,
                                     out_dir=str(tmp_path / "out"), skip_unfinished=False, data_store=False)
            finally:
                oceanval.reset()


ANALYSED = {
    "Ice": ("siconc-t", lambda get: get("siconc-t")),
    "Percent": ("siconc-t*100-siconc_t", lambda get: get("siconc-t") * 100 - get("siconc_t")),
    "Minus": ("ta-tb", lambda get: get("ta") - get("tb")),
    "Both": ("siconc-t+siconc_t", lambda get: get("siconc-t") + get("siconc_t")),
}


def rows_of(simulation, variables):
    rows = analysis.check_arguments(variables, climatology={name: {"start": 2000, "end": 2000, "surface": True} for name in variables})
    for row in rows:
        row["as_missing"] = None
    analysis.locate_rows(rows, simulation, 0, None, None, 0, skip_unfinished=False)
    return rows


class TestAnalyze:
    def test_each_is_worked_out_from_the_right_variable(self, simulation):
        for row in rows_of(simulation, {name: text for name, (text, _) in ANALYSED.items()}):
            ds = analysis.monthly_means_of(row["files"], row, analysis.SURFACE, (2000, 2000), 0, row["levels"])
            with netCDF4.Dataset(ds[0]) as found:
                assert np.allclose(np.squeeze(found[row["key"]][:]), monthly(simulation, ANALYSED[row["name"]][1]), atol=2e-3), row["name"]

    def test_the_rows_say_what_was_read(self, simulation):
        rows = {row["name"]: row for row in rows_of(simulation, {name: text for name, (text, _) in ANALYSED.items()})}
        assert rows["Ice"]["parts"] == ["siconc-t"] and rows["Ice"]["formula"] is None
        assert rows["Percent"]["parts"] == ["siconc-t", "siconc_t"]
        assert rows["Percent"]["long_name"].startswith("siconc-t*100-siconc_t, of ")
        assert rows["Minus"]["parts"] == ["ta", "tb"]

    def test_what_could_be_either_is_refused_and_what_is_missing_is_named(self, tmp_path):
        write(str(tmp_path / "ocean_200001.nc"), {"a-b": 1.0, "a": 5.0, "b": 9.0})
        with pytest.raises(ValueError, match="could be the variable of that name or a calculation"):
            rows_of(str(tmp_path), {"X": "a-b"})
        assert rows_of(str(tmp_path), {"X": '"a-b"'})[0]["parts"] == ["a-b"]
        assert rows_of(str(tmp_path), {"X": "(a)-b"})[0]["parts"] == ["a", "b"]
        with pytest.raises(ValueError, match="zz is not in the simulation's output"):
            rows_of(str(tmp_path), {"X": "a-b+zz"})


class TestMonitor:
    def test_it_reads_the_right_variable(self, simulation, tmp_path):
        oceanval.monitor(sim_dir=simulation, variables={name: text for name, (text, _) in ANALYSED.items()}, n_dirs_down=0,
                         out_dir=str(tmp_path), cores=1, view=False, watch=False, report=False)
        weights = np.cos(np.radians(LAT))[:, None] * np.ones(len(LON))
        folder = tmp_path / "oceanval_monitor" / "cache"
        for name, (_, work) in ANALYSED.items():
            found = pd.read_csv(folder / f"{analysis.variable_key(name)}.csv")
            wanted = work(lambda which: read(simulation, which))
            assert np.allclose(found["max"], wanted.max(axis=(1, 2)), atol=1e-3), name
            assert np.allclose(found["min"], wanted.min(axis=(1, 2)), atol=1e-3), name
            low, high = (wanted.min(), wanted.max())
            assert ((found["mean"] >= low) & (found["mean"] <= high)).all() and weights.min() > 0


class TestTheWindow:
    """The app's steps: what they check, keep, show and write in the script."""

    @pytest.fixture(scope="class")
    def found(self, simulation):
        return analysis.streams(simulation, 0)

    def test_the_variables_steps_take_the_name_as_it_is(self, found):
        rows = [{"name": name, "model_variable": text, "filled": False} for name, (text, _) in ANALYSED.items()]
        placed, errors = analysis_forms.check_rows(rows, found, lambda files: "1d")
        assert errors == {}
        by_name = {row["name"]: row for row in placed}
        # as typed, for the script; as read, for what reads it again
        assert by_name["Ice"]["model_variable"] == "siconc-t" and by_name["Ice"]["read_as"] == '"siconc-t"'
        assert by_name["Ice"]["parts"] == ["siconc-t"] and by_name["Minus"]["parts"] == ["ta", "tb"]
        types, errors = analysis_forms.check_community_rows(
            [{"name": "A", "model_variable": "siconc-t"}, {"name": "B", "model_variable": "ta-tb"}], analysis_forms.picker_state(found)["available"]
        )
        assert errors == {} and types == {"A": "siconc-t", "B": "ta-tb"}
        variables, _, errors = monitor_forms.check_rows(
            [{"name": "Ice", "model_variable": "siconc-t", "files": ""}], found, {stream["pattern"]: "1d" for stream in found}
        )
        assert errors == {} and variables == {"Ice": "siconc-t"}

    def test_the_comparisons_units_step_does_not_take_it_for_a_formula(self, found):
        rows = [{"name": "Ice", "models": {"A": "siconc-t", "B": "siconc_t"}, "filled": False}]
        placed, errors = sim_compare_forms.check_rows(rows, {"A": found, "B": found})
        assert errors == {} and sim_compare_forms.unit_rows(placed) == []
        rows = [{"name": "Ice", "models": {"A": "siconc-t", "B": "siconc-t*100"}, "filled": False}]
        placed, _ = sim_compare_forms.check_rows(rows, {"A": found, "B": found})
        (row,) = sim_compare_forms.unit_rows(placed)
        assert row["check"]["status"] == "formula" and "(siconc-t*100)" in row["check"]["note"]

    def test_validates_units_step_reads_the_units_of_the_variable(self):
        model = units._model_side('"siconc-t"', {"siconc-t": "1"})
        assert model["parts"] == [{"name": "siconc-t", "units": "1"}] and model["formula"] is None and model["variable"] == "siconc-t"
        model = units._model_side('"siconc-t"*100', {"siconc-t": "1"})
        assert model["formula"] == "siconc-t*100" and model["parts"] == [{"name": "siconc-t", "units": "1"}]

    def test_what_oceanval_finds_can_be_read_again(self):
        def contents(*names):
            return pd.DataFrame({"variable": names, "long_name": ["Sea-ice area fraction"] + ["x"] * (len(names) - 1),
                                 "nlevels": 1, "unit": ["1"] * len(names)})

        standard = {"siconc-t": "sea_ice_area_fraction"}
        assert contents_mapping(contents("siconc-t", "x"), None, standard)[0]["siconc"] == "siconc-t"
        # the output has a siconc and a t too: what is filled in is the variable, in quotes
        assert contents_mapping(contents("siconc-t", "siconc", "t"), None, standard)[0]["siconc"] == '"siconc-t"'

    def test_the_answers_are_checked_against_the_output(self):
        available = {"siconc-t", "x"}
        assert _unknown_variables("siconc-t*2", available) == []
        assert model_variable_problem("siconc-t", available) is None
        assert _unknown_variables("siconc-u", available) == ["siconc", "u"]
        assert "could be the variable" in model_variable_problem("a-b", {"a", "b", "a-b"})

    def test_the_script_has_the_name_and_can_be_run(self):
        for given in ("siconc-t", '"a-b"', "a+2*b"):
            line = f"dict(model_variable={_as_text(given)})"
            assert eval(line)["model_variable"] == given  # noqa: S307
        assert _as_text("siconc-t") == '"siconc-t"'

    def test_the_check_of_a_file_pattern_is_of_the_variable(self):
        details = {"files": {"p": ["a.nc"]}, "rows": [{"model_variable": "siconc-t", "parts": ["siconc-t"], "pattern": "p"}]}
        assert pattern_checks.requests(details, "sim")[0]["variable"] == "siconc-t"


class TestCompareSimulations:
    def test_each_simulations_own_names_are_read(self, simulation, tmp_path):
        """siconc-t in one, and siconc_t in the other, which has no siconc-t"""
        other = tmp_path / "other"
        for month in range(1, 13):
            write(str(other / f"ocean_2000{month:02d}.nc"), {"siconc_t": 3.0})
        oceanval.compare_simulations(
            simulations={"A": {"sim_dir": simulation, "n_dirs_down": 0}, "B": {"sim_dir": str(other), "n_dirs_down": 0}},
            variables={"Ice": {"A": "siconc-t", "B": "siconc_t"}},
            climatology={"Ice": {"start": 2000, "end": 2000, "surface": True}},
            out_dir=str(tmp_path), cores=1, view=False, skip_unfinished=False,
        )
        files = {
            name: [path for path in glob.glob(f"{tmp_path}/**/ice_surface_monthly.nc", recursive=True) if f"{os.sep}{name}{os.sep}" in path.lower()]
            for name in ("a", "b")
        }
        for key, folder, which in (("a", simulation, "siconc-t"), ("b", str(other), "siconc_t")):
            assert files[key], glob.glob(f"{tmp_path}/**/*.nc", recursive=True)
            with netCDF4.Dataset(files[key][0]) as ds:
                assert np.allclose(np.squeeze(ds["ice"][:]), monthly(folder, lambda get, which=which: get(which)), atol=2e-3)
        # the report names each as its own simulation's files do
        pages = "".join(open(path, encoding="utf-8").read() for path in glob.glob(f"{tmp_path}/**/001_*.html", recursive=True))
        assert "<code>siconc-t</code>" in pages and "<code>siconc_t</code>" in pages and "__ov" not in pages


class TestTheApp:
    """Analyze's steps in the window, from the row to the script."""

    @pytest.fixture
    def app(self, simulation, tmp_path):
        from oceanval.app import App

        app = App(cwd=str(tmp_path))
        app.start()
        yield app
        app.close()

    def test_the_row_the_page_and_the_script(self, app, simulation, monkeypatch, browser):
        import ast

        started = []
        monkeypatch.setattr(app, "start_run", lambda args, label: started.append(args))
        rows = {"Ice": "siconc-t", "Percent": "siconc-t*100", "Minus": "ta-tb"}
        made_of = ["", "Expression based on siconc-t", "Expression based on ta, tb"]
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(app.url)
        page.wait_for_selector("#view-home:not([hidden])")
        page.click("#home-analyze")
        page.click("#model-bgc")
        page.click("#menu-analyze")
        page.wait_for_selector("#view-setup:not([hidden])")
        page.fill("#f-simdir", simulation)
        page.fill("#f-ndown", "0")
        page.wait_for_function("() => !document.querySelector('#continue').disabled")
        page.click("#continue")
        page.wait_for_selector("#av-main:not([hidden])", timeout=60000)
        for at, (name, text) in enumerate(rows.items()):
            if at:
                page.locator("#av-rows > tr").nth(at - 1).locator(".analyze-add").click()
            row = page.locator("#av-rows > tr").nth(at)
            row.locator("td").first.locator("input").first.fill(name)
            row.locator("td").nth(1).locator("input").first.fill(text)
            assert made_of[at] in row.inner_text() and "not in" not in row.inner_text()
            assert made_of[at] or "based on" not in row.inner_text()
        page.locator("#av-lede").click()
        page.click("#av-continue")
        page.wait_for_selector("#view-analyze-files:not([hidden])")
        wait_for(lambda: app.analyze_check is not None and app.analyze_check.status != "running")
        page.wait_for_function("() => document.querySelector('#view-analyze-files').innerText.includes('siconc-t')")
        shown = page.inner_text("#view-analyze-files")
        assert '"siconc-t"' not in shown and "siconc-t" in shown and errors == []
        page.close()
        analyze = get_json(app, "/api/state")[1]["analyze"]
        assert {row["name"]: row["model_variable"] for row in analyze["rows"]} == rows

        assert post(app, "/api/analyze_files") == (200, {"ok": True})
        used = {name: {"use": True, "start": "2000", "end": "2000", "surface": True} for name in rows}
        assert post(app, "/api/analyze_option", {"kind": "climatology", "form": {"rows": used, "thickness": ""}})[0] == 200
        assert post(app, "/api/analyze_option", {"kind": "cores", "form": {"cores": "1"}}) == (200, {"ok": True})
        assert post(app, "/api/analyze_run") == (200, {"ok": True})
        call = ast.parse(open(started[0][1]).read()).body[-1].value
        given = {keyword.arg: ast.literal_eval(keyword.value) for keyword in call.keywords}
        assert given["variables"] == rows
