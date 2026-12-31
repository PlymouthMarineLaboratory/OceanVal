"""ROMS output (oceanval.roms): its time is called ocean_time, so nctoolkit gives point matchups no dates, and each
observation was paired with the mean of every day matched. The user is told which variable is read as the time, and
approves it, on the page that lists the files in Analyze and in Validate."""

import glob
import os
import pickle

import netCDF4
import numpy as np
import pandas as pd
import pytest
import xarray as xr

import oceanval
from oceanval import matchall, roms
from oceanval.app import App
from test_app import leftover_dir, post, wait_for  # noqa: F401 (leftover_dir is autouse)
from test_grid_approval import SCRIPT, asked, to_analyze_files
from test_grid_beside import AT, NX, NY, add, afresh, observations, places  # noqa: F401 (afresh is autouse)

WAITING = (409, {"ok": False, "error": "Approve the variable the time is read from first."})
DAYS = (15, 16, 17)


def ocean(path, time="ocean_time", days=DAYS, units="days since 2000-01-01", header=None, dims=("eta_rho", "xi_rho")):
    """ROMS output whose temperature is 10 times the day, everywhere."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    lon, lat = places()
    with netCDF4.Dataset(path, "w") as data:
        if header:
            data.type = header
        data.createDimension(time, None)
        for dim, size in zip(dims, (NY, NX)):
            data.createDimension(dim, size)
        times = data.createVariable(time, "f8", (time,))
        times.setncatts({"units": units, "long_name": "averaged time since initialization"})
        times[:] = np.array(days) - 1
        for name, values, unit in (("lon_rho", lon, "degrees_east"), ("lat_rho", lat, "degrees_north")):
            one = data.createVariable(name, "f8", dims)
            one.units = unit
            one[:] = values
        temp = data.createVariable("thetao", "f4", (time, *dims), fill_value=1e20)
        temp.setncatts({"units": "degC", "coordinates": f"lon_rho lat_rho {time}"})
        temp[:] = 10.0 * np.array(days)[:, None, None]
    return str(path)


def on_days(folder, days=DAYS):
    """Observations at one place on each day: the model's values of those days."""
    lon, lat = places()
    os.makedirs(folder, exist_ok=True)
    at = [(lon[j, i], lat[j, i]) for j, i in ((5, 6), (12, 20))]
    pd.DataFrame([
        {"lon": x, "lat": y, "year": 2000, "month": 1, "day": day, "observation": 10.0 * day} for x, y in at for day in days
    ]).to_csv(f"{folder}/obs.csv", index=False)
    return str(folder)


def matched(cache=False, point_time_res=("year", "month", "day")):
    oceanval.reset()
    oceanval.add_point_comparison(name="temperature", source="mine", model_variable="thetao", obs_path="obs")
    oceanval.matchup(sim_dir="sim", start=2000, end=2000, ask=False, n_dirs_down=0, cache=cache, cores=1,
                     point_time_res=list(point_time_res))
    [path] = glob.glob("oceanval_matchups/point/surface/temperature/mine/*_surface_temperature.csv")
    return pd.read_csv(path)


class TestEachObservationHasItsOwnDay:
    def test_days_in_one_file(self):
        ocean("sim/out_2000.nc")
        on_days("obs")
        got = matched()
        assert len(got) == 6
        assert np.allclose(got.model, got.observation, atol=1e-3)

    def test_a_file_a_day(self):
        for day in DAYS:
            ocean(f"sim/out_200001{day}.nc", days=(day,))
        on_days("obs")
        got = matched()
        assert len(got) == 6
        assert np.allclose(got.model, got.observation, atol=1e-3)

    def test_a_matchup_kept_without_dates_is_made_again(self):
        ocean("sim/out_2000.nc")
        on_days("obs")
        matched(cache=True)
        kept = glob.glob(".cache_oceanval/output/*.pkl")
        assert kept
        for path in kept:
            # as an earlier version kept it
            with open(path, "rb") as f:
                frame = pickle.load(f)
            with open(path, "wb") as f:
                pickle.dump(frame.drop(columns=["year", "month", "day"]), f)
        got = matched(cache=True)
        assert np.allclose(got.model, got.observation, atol=1e-3)
        # and what is kept now is used
        made = len(glob.glob(".cache_oceanval/output/*.pkl"))
        got = matched(cache=True)
        assert np.allclose(got.model, got.observation, atol=1e-3)
        assert len(glob.glob(".cache_oceanval/output/*.pkl")) == made


class TestDatesOfMatchedValues:
    PLACES = pd.DataFrame({"lon": 1.0, "lat": 2.0, "year": 2000, "month": 1, "day": [1, 2]})

    def test_from_the_time_whatever_its_name(self):
        found = pd.DataFrame({"lon": 1.0, "lat": 2.0, "ocean_time": pd.to_datetime(["2000-01-01", "2000-01-02"]), "v": [3.0, 4.0]})
        got = matchall._with_dates(found, self.PLACES)
        assert got[["year", "month", "day"]].values.tolist() == [[2000, 1, 1], [2000, 1, 2]]

    def test_left_alone_if_they_are_there_or_not_asked_for(self):
        assert matchall._with_dates(self.PLACES, self.PLACES) is self.PLACES
        found = pd.DataFrame({"lon": [1.0], "lat": [2.0], "v": [3.0]})
        assert matchall._with_dates(found, self.PLACES[["lon", "lat"]]) is found

    def test_the_one_date_matched(self):
        found = pd.DataFrame({"lon": [1.0], "lat": [2.0], "v": [3.0]})
        got = matchall._with_dates(found, self.PLACES[:1])
        assert got[["year", "month", "day"]].values.tolist() == [[2000, 1, 1]]

    def test_never_averaged_over_the_days_without_a_word(self):
        found = pd.DataFrame({"lon": [1.0], "lat": [2.0], "v": [3.0]})
        with pytest.raises(ValueError, match="dates of the model's values cannot be read"):
            matchall._with_dates(found, self.PLACES)


class TestToldApart:
    @pytest.mark.parametrize("header, dims, is_roms", [
        (None, ("eta_rho", "xi_rho"), True),
        ("ROMS/TOMS nonlinear model averages file", ("lat", "lon"), True),
        ("CROCO history file", ("y", "x"), True),
        ("from chromosomes", ("y", "x"), False),
        (None, ("y", "x"), False),
    ])
    def test_by_its_dimensions_or_its_header(self, header, dims, is_roms):
        with xr.open_dataset(ocean("sim/a.nc", header=header, dims=dims), decode_times=False) as data:
            assert roms.is_roms(data) is is_roms

    def test_what_its_time_is_read_from(self):
        path = ocean("sim/a.nc")
        [time] = roms.times_read([(path, "thetao"), (path, "thetao"), ("missing.nc", "thetao")])
        assert time == {"time": "ocean_time", "units": "days since 2000-01-01", "first": "2000-01-15", "variables": ["thetao"]}
        assert roms.sentence(time) == (
            "OceanVal thinks this is ROMS output. The time of thetao is read from ocean_time, whose first date is 2000-01-15."
        )

    def test_a_time_with_no_dates(self):
        [time] = roms.times_read([(ocean("sim/a.nc", time="time", units="second"), "thetao")])
        assert (time["time"], time["first"]) == ("time", None)
        assert 'read from time, which has no dates (its units are "second")' in roms.sentence(time)

    def test_nothing_for_other_output(self):
        assert roms.times_read([(ocean("sim/a.nc", dims=("y", "x")), "thetao")]) == []


@pytest.fixture
def app(tmp_path):
    app = App(cwd=str(tmp_path))
    app.start()
    yield app
    app.close()


class TestAnalyze:
    def test_it_waits_until_the_time_is_approved(self, app, tmp_path, browser):
        ocean(tmp_path / "sim/out_2000.nc")
        check = to_analyze_files(app)
        assert [each["time"] for each in check["roms"]] == ["ocean_time"]
        assert post(app, "/api/analyze_files") == WAITING
        assert post(app, "/api/analyze_files", {"times": ["time"]}) == WAITING
        page = browser.new_page(viewport={"width": 1400, "height": 1000})
        try:
            page.goto(app.url)
            page.wait_for_selector("#af-roms:not([hidden])")
            said = page.inner_text("#af-roms")
            assert "OceanVal thinks this is ROMS output" in said
            assert "The time of thetao is read from ocean_time, whose first date is 2000-01-15." in said
            assert page.is_hidden("#af-grids")
            assert page.is_disabled("#af-continue")
            assert "is-needed" in page.get_attribute("#af-roms-approve", "class")
            page.check("#af-roms-approve")
            page.wait_for_selector("#af-continue:enabled")
            page.uncheck("#af-roms-approve")
            page.wait_for_selector("#af-continue:disabled")
            page.check("#af-roms-approve")
            page.click("#af-continue")
            wait_for(lambda: app.view == "analyze_options")
        finally:
            page.close()

    def test_nothing_is_asked_of_other_output(self, app, tmp_path):
        ocean(tmp_path / "sim/out_2000.nc", dims=("y", "x"))
        assert to_analyze_files(app)["roms"] == []
        assert post(app, "/api/analyze_files") == (200, {"ok": True})


class TestValidate:
    def test_the_question_has_the_time(self, tmp_path, capsys):
        ocean(tmp_path / "sim/out_2000.nc")
        add("mine", observations("obs", *AT))
        assert [each["time"] for each in asked()["roms"]] == ["ocean_time"]
        # said at a terminal before it asks
        assert capsys.readouterr().out.count("is read from ocean_time") == 1

    def test_the_page(self, app, tmp_path, browser):
        ocean(tmp_path / "sim/out_2000.nc")
        observations("obs", *AT)
        (tmp_path / "matchup.py").write_text(SCRIPT)
        app.action = "matchup"
        app.start_run(["matchup", str(tmp_path / "matchup.py")], "python matchup.py")
        page = browser.new_page(viewport={"width": 1400, "height": 1000})
        try:
            page.goto(app.url)
            page.wait_for_selector("#review-roms:not([hidden])", timeout=90000)
            assert "is read from ocean_time" in page.inner_text("#review-roms")
            assert page.is_disabled("#review-yes")
            question = app.question
            assert post(app, "/api/answer", {"id": question.id, "answer": "y"}) == WAITING
            assert app.question is question
            page.check("#review-roms-approve")
            page.wait_for_selector("#review-yes:enabled")
            page.click("#review-yes")
            wait_for(lambda: app.question is None or app.view != "running")
        finally:
            page.close()
