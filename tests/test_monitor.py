"""The simulation monitor (oceanval.sim_monitor): what it keeps of each finished
file, that nothing is read twice, and that it carries on as files appear. The
report is left out here (tests/test_monitor_report.py builds it)."""

import datetime
import json
import os
import re
import time

import netCDF4
import numpy as np
import pandas as pd
import pytest

from oceanval import sim_monitor, monitor_checks, monitor_read, unfinished

LEVELS, ROWS, COLUMNS = 3, 4, 5
DAYS = (5, 6, 7)


def field(year, month, day=0, offset=0.0):
    """Values on (level, lat, lon), NaN on land and below the sea bed, that
    differ from one time to the next."""
    rng = np.random.default_rng(year * 10000 + month * 100 + day)
    values = rng.normal(10.0 + month + offset, 2.0, (LEVELS, ROWS, COLUMNS))
    values[:, 0, 0] = np.nan
    values[2:, :, 3:] = np.nan
    return values


def write_file(path, year, month, days, variables=("votemper", "vosaline"), offset=0.0):
    """One output file of the made-up model: a time step for each of days of
    the month, of the 3D variables and a 2D sea surface height."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with netCDF4.Dataset(path, "w") as ds:
        ds.createDimension("time_counter", None)
        ds.createDimension("deptht", LEVELS)
        ds.createDimension("lat", ROWS)
        ds.createDimension("lon", COLUMNS)
        time_counter = ds.createVariable("time_counter", "f8", ("time_counter",))
        time_counter.units = "days since 1990-01-01 00:00:00"
        time_counter.calendar = "standard"
        time_counter.standard_name = "time"
        time_counter[:] = [(datetime.date(year, month, day) - datetime.date(1990, 1, 1)).days + 0.5 for day in days]
        depth = ds.createVariable("deptht", "f4", ("deptht",))
        depth.positive = "down"
        depth.units = "m"
        depth.axis = "Z"
        depth[:] = [0.5, 2.0, 5.0]
        lat = ds.createVariable("lat", "f8", ("lat",))
        lat.units = "degrees_north"
        lat.standard_name = "latitude"
        lat[:] = 50 + np.arange(ROWS)
        lon = ds.createVariable("lon", "f8", ("lon",))
        lon.units = "degrees_east"
        lon.standard_name = "longitude"
        lon[:] = np.arange(COLUMNS)
        for number, name in enumerate(variables):
            variable = ds.createVariable(name, "f4", ("time_counter", "deptht", "lat", "lon"), fill_value=1e20)
            variable.units = "degC" if name == "votemper" else "1e-3"
            variable.long_name = name
            values = np.array([field(year, month, day, offset + 20 * number) for day in days])
            variable[:] = np.where(np.isnan(values), 1e20, values)
        ssh = ds.createVariable("zos", "f4", ("time_counter", "lat", "lon"), fill_value=1e20)
        ssh.units = "m"
        ssh.long_name = "sea surface height"
        values = np.array([field(year, month, day, offset)[0] / 100 for day in days])
        ssh[:] = np.where(np.isnan(values), 1e20, values)
    return str(path)


def monthly_path(sim, year, month):
    return os.path.join(sim, f"{year}", f"{month:02d}", f"model_1m_{year}{month:02d}01_{year}{month:02d}28_grid_T.nc")


def daily_path(sim, year, month):
    return os.path.join(sim, f"{year}", f"{month:02d}", f"model_1d_{year}{month:02d}01_{year}{month:02d}28_grid_T.nc")


def add_month(sim, year, month, offset=0.0, daily=True):
    """A month of output: a monthly-mean file, and (daily) a file of its days."""
    paths = [write_file(monthly_path(sim, year, month), year, month, (15,), offset=offset)]
    if daily:
        paths.append(write_file(daily_path(sim, year, month), year, month, DAYS, offset=offset))
    return paths


@pytest.fixture
def sim(tmp_path):
    """A run that has written January to April 2000."""
    root = str(tmp_path / "sim")
    for month in (1, 2, 3, 4):
        add_month(root, 2000, month)
    return root


@pytest.fixture
def reads(monkeypatch):
    """The files read, as they are (with cores=1 they are read in this process)."""
    read = []
    read_task = monitor_read.read_task

    def recording(task):
        read.append((os.path.basename(task[0]), sorted(spec["key"] for spec in task[1])))
        return read_task(task)

    monkeypatch.setattr(monitor_read, "read_task", recording)
    return read


def run(sim, out, **changes):
    arguments = dict(
        sim_dir=sim, variables={"Temperature": "votemper"}, n_dirs_down=2, cores=1, out_dir=str(out),
        watch=False, report=False, view=False,
    )
    arguments.update(changes)
    return sim_monitor.monitor(**arguments)


def kept(folder, key="temperature"):
    return pd.read_csv(os.path.join(folder, "cache", f"{key}.csv"))


def expected_row(year, month, day, offset=0.0):
    values = field(year, month, day, offset).astype("f4").astype("f8")
    return float(np.nanmean(values[0])), float(np.nanmin(values)), float(np.nanmax(values))


class TestWhatIsKept:
    def test_the_surface_mean_and_the_extremes_of_each_time_step(self, sim, tmp_path):
        folder = run(sim, tmp_path / "out")

        frame = kept(folder)
        assert folder == str(tmp_path / "out" / "oceanval_monitor")
        assert list(frame.columns) == sim_monitor.COLUMNS
        assert list(frame["time"]) == [f"2000-{month:02d}-15T12:00:00" for month in (1, 2, 3, 4)]
        for row in frame.itertuples():
            month = int(row.time[5:7])
            mean, low, high = expected_row(2000, month, 15)
            assert row.mean == pytest.approx(mean)
            assert (row.min, row.max) == (low, high)
            assert row.file == os.path.join("2000", f"{month:02d}", os.path.basename(monthly_path(sim, 2000, month)))
            assert row.nonfinite == 0

    def test_the_monthly_means_are_read_where_a_variable_is_also_daily(self, sim, tmp_path):
        """The least to read"""
        folder = run(sim, tmp_path / "out")

        variable = sim_monitor.load(folder)["variables"][0]
        assert (variable["pattern"], variable["time_res"]) == ("model_1m_**_**_grid_T.nc", "monthly")
        assert variable["files"] == {"found": 4, "read": 4, "failed": 0}
        assert variable["steps"] == 4

    @pytest.mark.parametrize("asked", ["1d", "model_1d_**_**_grid_T.nc"])
    def test_the_daily_files_when_they_are_asked_for(self, sim, tmp_path, asked):
        folder = run(sim, tmp_path / "out", files={"Temperature": asked})

        frame = kept(folder)
        assert sim_monitor.load(folder)["variables"][0]["time_res"] == "1d"
        assert len(frame) == 4 * len(DAYS)
        assert list(frame["step"][:3]) == [0, 1, 2]
        mean, low, high = expected_row(2000, 2, 7)
        row = frame[frame["time"] == "2000-02-07T12:00:00"].iloc[0]
        assert row["mean"] == pytest.approx(mean) and (row["min"], row["max"]) == (low, high)

    def test_several_variables_a_sum_and_one_with_no_levels(self, sim, tmp_path):
        folder = run(
            sim, tmp_path / "out",
            variables={"Temperature": "votemper", "Both": "votemper+vosaline", "Sea surface height": "zos"},
        )

        info = sim_monitor.load(folder)
        assert [one["key"] for one in info["variables"]] == ["temperature", "both", "sea_surface_height"]
        assert [one["preset"] for one in info["variables"]] == ["temperature", None, "ssh"]
        both = kept(folder, "both")
        a = field(2000, 3, 15).astype("f4").astype("f8")
        b = field(2000, 3, 15, 20.0).astype("f4").astype("f8")
        row = both[both["time"] == "2000-03-15T12:00:00"].iloc[0]
        assert row["mean"] == pytest.approx(float(np.nanmean((a + b)[0])))
        assert row["max"] == pytest.approx(float(np.nanmax(a + b)))
        ssh = kept(folder, "sea_surface_height")
        assert ssh["max"].iloc[0] == float(np.nanmax((field(2000, 1, 15)[0] / 100).astype("f4")))

    def test_a_range_treated_as_missing(self, sim, tmp_path):
        folder = run(sim, tmp_path / "out", as_missing=[-1000.0, 9.5])

        frame = kept(folder)
        assert frame["min"].min() > 9.5

    @pytest.mark.parametrize("ersem", [True, False])
    def test_zeros_are_missing_in_nemo_ersem_output(self, tmp_path, ersem):
        """NEMO-ERSEM writes 0 on land and below the sea bed: left out unless
        as_missing is given, as validate and Analyze do; other output keeps its zeros"""
        from oceanval.recipes_gui import ERSEM_VARIABLES

        names = sorted(ERSEM_VARIABLES - {"N3_n"})[:21] if ersem else ["votemper"]
        root = str(tmp_path / "sim")
        for month in (1, 2):
            path = write_file(monthly_path(root, 2000, month), 2000, month, (15,), variables=("N3_n", *names))
            with netCDF4.Dataset(path, "a") as ds:
                values = ds["N3_n"][:]
                ds["N3_n"][:] = np.where(np.ma.getmaskarray(values), 0.0, values)

        folder = run(root, tmp_path / "out", variables={"Nitrate": "N3_n"})
        given = run(root, tmp_path / "given", variables={"Nitrate": "N3_n"}, as_missing=-5.0)

        if ersem:
            assert kept(folder, "nitrate")["min"].min() > 0
            assert sim_monitor.load(folder)["as_missing"] == 0.0
        else:
            assert kept(folder, "nitrate")["min"].min() == 0
        assert kept(given, "nitrate")["min"].min() == 0


@pytest.fixture(scope="module")
def estuary(tmp_path_factory):
    """Two months of daily raw FVCOM output (tests/viewer_simulations.fvcom_months)"""
    from viewer_simulations import fvcom_months

    return fvcom_months(str(tmp_path_factory.mktemp("estuary") / "sim"), months=((2012, 1), (2012, 2)))


class TestRawFVCOMOutput:
    """Raw FVCOM output (tests/viewer_simulations.fvcom_months): read on its
    mesh, every node or element counting the same, its first sigma layer the
    surface; the numbers expected are read with netCDF4"""

    def test_the_nodes_and_elements_of_each_time_step(self, estuary, tmp_path):
        folder = run(
            estuary, tmp_path / "out", n_dirs_down=1,
            variables={"Temperature": "temp", "Eastward velocity": "u", "Sea surface height": "zeta"},
        )

        info = sim_monitor.load(folder)
        assert [one["key"] for one in info["variables"]] == ["temperature", "eastward_velocity", "sea_surface_height"]
        assert info["as_missing"] is None
        for key, name in (("temperature", "temp"), ("eastward_velocity", "u"), ("sea_surface_height", "zeta")):
            frame = kept(folder, key)
            assert len(frame) == 31 + 29
            for month in (1, 2):
                path = os.path.join(estuary, "2012", f"estuary_2012{month:02d}.nc")
                with netCDF4.Dataset(path) as ds:
                    values = np.asarray(ds[name][:], dtype="f8")
                rows = frame[frame["file"] == os.path.join("2012", os.path.basename(path))]
                assert list(rows["time"][:2]) == [f"2012-{month:02d}-01T00:00:00", f"2012-{month:02d}-02T00:00:00"]
                for row, step in zip(rows.itertuples(), values):
                    surface = step[0] if step.ndim == 2 else step
                    assert row.mean == pytest.approx(float(np.mean(surface)))
                    assert (row.min, row.max) == (float(step.min()), float(step.max()))

    def test_the_rows_it_starts_with_are_read_with_their_presets(self, estuary, tmp_path):
        """the window starts with every variable OceanVal knows that the simulation holds: FVCOM's
        surface elevation (on the nodes) and currents (on the elements) are found by their names"""
        from oceanval import analysis, analysis_forms, monitor_forms

        rows = monitor_forms.preset_rows(analysis_forms.presets(analysis.streams(estuary, 1)))
        variables = {row["name"]: row["model_variable"] for row in rows}
        assert variables == {"Meridional current": "v", "Sea surface height": "zeta", "Temperature": "temp", "Zonal current": "u"}
        folder = run(estuary, tmp_path / "out", n_dirs_down=1, variables=variables)

        info = sim_monitor.load(folder)
        assert {one["key"]: one["preset"] for one in info["variables"]} == {
            "meridional_current": "vo", "sea_surface_height": "ssh", "temperature": "temperature", "zonal_current": "uo",
        }
        frame = kept(folder, "meridional_current")
        assert len(frame) == 31 + 29
        with netCDF4.Dataset(os.path.join(estuary, "2012", "estuary_201201.nc")) as ds:
            v = np.asarray(ds["v"][:], dtype="f8")
        first = frame.iloc[0]
        # the top sigma layer of every element
        assert first["mean"] == pytest.approx(float(np.mean(v[0, 0])))
        assert (first["min"], first["max"]) == (float(v[0].min()), float(v[0].max()))

    @pytest.mark.parametrize(
        "model_variable, said",
        [
            ("temp+u", "Both: temp and u are not all on the same part of the FVCOM mesh"),
            ("temp+zeta", r"Both: temp \(the sigma layers\) and zeta \(no vertical dimension\) are not all on the same levels"),
        ],
    )
    def test_a_sum_of_parts_on_different_parts_of_the_mesh_is_refused(self, estuary, tmp_path, model_variable, said):
        with pytest.raises(ValueError, match=said):
            run(estuary, tmp_path / "out", n_dirs_down=1, variables={"Both": model_variable})

    def test_zeros_are_values_in_fvcom_ersem_output(self, tmp_path):
        """Every cell of FVCOM's mesh is water, so an ERSEM 0 in it is a value (the user's choice, 2026-12-14)"""
        from oceanval.recipes_gui import ERSEM_VARIABLES
        from viewer_simulations import fvcom_file

        (tmp_path / "sim").mkdir()
        path = fvcom_file(str(tmp_path / "sim" / "estuary_0001.nc"))
        with netCDF4.Dataset(path, "a") as ds:
            for name in ["N3_n", *sorted(ERSEM_VARIABLES - {"N3_n"})[:21]]:
                variable = ds.createVariable(name, "f4", ("time", "siglay", "node"))
                variable.units = "mmol N/m^3"
                values = np.full(variable.shape, 5.0)
                values[1, 2, 3] = 0.0
                variable[:] = values

        folder = run(str(tmp_path / "sim"), tmp_path / "out", n_dirs_down=0, variables={"Nitrate": "N3_n"})

        assert sim_monitor.load(folder)["as_missing"] is None
        assert kept(folder, "nitrate")["min"].min() == 0
        streams = [{"pattern": "estuary_**.nc", "files": [path], "variables": dict.fromkeys(ERSEM_VARIABLES), "fvcom": True}]
        assert not sim_monitor.ersem_output(streams)
        assert sim_monitor.ersem_output([dict(streams[0], fvcom=False)])

    def test_the_bounds_of_the_literature_converted_your_own_and_none(self, sim, tmp_path):
        variables = {"Temperature": "votemper", "Salinity": "vosaline", "Mine": "zos"}
        folder = run(sim, tmp_path / "out", variables=variables, bounds={"Salinity": None, "Mine": (-0.05, 0.05)})

        found = {one["name"]: one for one in sim_monitor.load(folder)["variables"]}
        temperature = found["Temperature"]["bounds"]
        assert (temperature["origin"], temperature["low"], temperature["high"], temperature["units"]) == ("literature", -2.5, 40.0, "degC")
        assert temperature["sources"] == ["argo_ctd"]
        assert found["Salinity"]["bounds"]["origin"] == "off"
        assert found["Salinity"]["checks"][monitor_checks.BOUNDS_CHECK] == "none given"
        # the sea surface height of the made-up model is 0.08 to 0.2: well above the highest
        mine = found["Mine"]
        assert (mine["bounds"]["origin"], mine["bounds"]["low"], mine["bounds"]["high"]) == ("own", -0.05, 0.05)
        assert mine["checks"][monitor_checks.BOUNDS_CHECK] == monitor_checks.RUNNING_AWAY

    def test_a_change_of_bounds_reads_nothing_again(self, sim, tmp_path, reads):
        run(sim, tmp_path / "out")
        read = len(reads)
        folder = run(sim, tmp_path / "out", bounds={"Temperature": (11.0, 12.0)})

        assert len(reads) == read
        assert sim_monitor.load(folder)["variables"][0]["checks"][monitor_checks.BOUNDS_CHECK] == monitor_checks.RUNNING_AWAY

    def test_what_the_checks_found_is_kept_with_it(self, sim, tmp_path):
        folder = run(sim, tmp_path / "out")

        info = sim_monitor.load(folder)
        variable = info["variables"][0]
        assert info["state"] == sim_monitor.STOPPED
        assert variable["status"] == monitor_checks.OK
        assert variable["checks"][monitor_checks.DRIFT] == monitor_checks.NEEDS_MORE
        assert (variable["first"], variable["latest"]) == ("2000-01-15T12:00:00", "2000-04-15T12:00:00")

    def test_several_cores_give_the_same(self, sim, tmp_path):
        variables = {"Temperature": "votemper", "Salinity": "vosaline"}
        one = run(sim, tmp_path / "one", variables=variables, files={"Temperature": "1d", "Salinity": "1d"})
        three = run(sim, tmp_path / "three", variables=variables, files={"Temperature": "1d", "Salinity": "1d"}, cores=3)

        for key in ("temperature", "salinity"):
            pd.testing.assert_frame_equal(kept(one, key), kept(three, key))


class TestTheMemoryOfTheWorkers:
    """A worker holds a time step of each part of a variable, however many time
    steps the file has: the number of workers is cut to what the memory free holds."""

    def rows(self, sim, variables):
        asked = sim_monitor.check_variables(variables, None)
        return sim_monitor.locate(asked, str(sim), 2)

    def test_what_a_worker_needs(self, sim):
        alone, summed = self.rows(sim, {"Temperature": "votemper", "Both": "votemper+vosaline"})
        step = LEVELS * ROWS * COLUMNS * 4
        slab = monitor_read.SLAB_CELLS * 8

        assert sim_monitor.memory_for(alone) == 3 * step + 8 * slab
        assert sim_monitor.memory_for(summed) == 4 * step + 10 * slab

    def test_fewer_workers_than_cores_when_memory_is_short(self, sim, monkeypatch):
        import psutil

        rows = self.rows(sim, {"Temperature": "votemper", "Both": "votemper+vosaline"})
        most = max(sim_monitor.memory_for(row) for row in rows)

        def free(amount):
            monkeypatch.setattr(psutil, "virtual_memory", lambda: type("Memory", (), {"available": amount})())

        free(100 * most / sim_monitor.MEMORY_SHARE)
        assert sim_monitor.workers_for(8, rows) == 8
        free(3.5 * most / sim_monitor.MEMORY_SHARE)
        assert sim_monitor.workers_for(8, rows) == 3
        free(most / 10)
        assert sim_monitor.workers_for(8, rows) == 1
        assert sim_monitor.workers_for(1, rows) == 1


class TestNothingIsReadTwice:
    def test_a_second_run_reads_nothing(self, sim, tmp_path, reads):
        run(sim, tmp_path / "out")
        first = list(reads)
        before = kept(str(tmp_path / "out" / "oceanval_monitor"))

        folder = run(sim, tmp_path / "out")

        assert len(first) == 4
        assert reads == first
        pd.testing.assert_frame_equal(kept(folder), before)

    def test_only_a_new_file_is_read(self, sim, tmp_path, reads):
        run(sim, tmp_path / "out")
        del reads[:]
        add_month(sim, 2000, 5)

        folder = run(sim, tmp_path / "out")

        assert reads == [(os.path.basename(monthly_path(sim, 2000, 5)), ["temperature"])]
        assert len(kept(folder)) == 5

    def test_a_file_that_changed_is_read_again(self, sim, tmp_path, reads):
        run(sim, tmp_path / "out")
        del reads[:]
        path = write_file(monthly_path(sim, 2000, 2), 2000, 2, (15,), offset=5.0)
        later = time.time() + 5
        os.utime(path, (later, later))

        folder = run(sim, tmp_path / "out")

        assert reads == [(os.path.basename(path), ["temperature"])]
        frame = kept(folder)
        assert len(frame) == 4
        row = frame[frame["time"] == "2000-02-15T12:00:00"].iloc[0]
        assert row["mean"] == pytest.approx(expected_row(2000, 2, 15, 5.0)[0])

    def test_a_file_is_opened_once_for_all_its_variables(self, sim, tmp_path, reads):
        run(sim, tmp_path / "out", variables={"Temperature": "votemper", "Salinity": "vosaline"})

        assert len(reads) == 4
        assert all(keys == ["salinity", "temperature"] for _, keys in reads)

    def test_a_variable_added_later_is_all_that_is_read(self, sim, tmp_path, reads):
        run(sim, tmp_path / "out")
        del reads[:]

        run(sim, tmp_path / "out", variables={"Temperature": "votemper", "Salinity": "vosaline"})

        assert len(reads) == 4
        assert all(keys == ["salinity"] for _, keys in reads)

    def test_a_variable_read_another_way_is_read_again(self, sim, tmp_path, reads):
        run(sim, tmp_path / "out")
        del reads[:]

        folder = run(sim, tmp_path / "out", as_missing=[-1000.0, 9.5])

        assert len(reads) == 4
        assert len(kept(folder)) == 4

    def test_a_file_that_cannot_be_read_is_not_tried_again_until_it_changes(self, sim, tmp_path, reads):
        broken = monthly_path(sim, 2000, 3)
        with open(broken, "wb") as file:
            file.write(b"\x89HDF\r\n\x1a\n" + b"0" * 200)
        # the first file of a stream is the one its variables are read from: it is sound

        folder = run(sim, tmp_path / "out")
        variable = sim_monitor.load(folder)["variables"][0]

        assert variable["files"] == {"found": 4, "read": 3, "failed": 1}
        assert list(variable["failures"]) == [os.path.join("2000", "03", os.path.basename(broken))]
        del reads[:]
        run(sim, tmp_path / "out")
        assert reads == []
        write_file(broken, 2000, 3, (15,))
        later = time.time() + 5
        os.utime(broken, (later, later))
        folder = run(sim, tmp_path / "out")
        assert sim_monitor.load(folder)["variables"][0]["files"] == {"found": 4, "read": 4, "failed": 0}

    def test_the_cache_of_another_simulation_is_not_used(self, sim, tmp_path, reads):
        run(sim, tmp_path / "out")
        other = str(tmp_path / "other")
        for month in (1, 2):
            add_month(other, 2000, month, offset=3.0)
        del reads[:]

        folder = run(other, tmp_path / "out")

        assert len(reads) == 2
        assert len(kept(folder)) == 2


class TestFilesStillBeingWritten:
    @pytest.fixture(autouse=True)
    def an_hour(self, monkeypatch):
        """conftest.py turns the wait off for the other tests, whose files are written just before they are read."""
        monkeypatch.setenv(unfinished.QUIET_ENV, "3600")

    def age(self, sim, seconds):
        then = time.time() - seconds
        for folder, _, names in os.walk(sim):
            for name in names:
                os.utime(os.path.join(folder, name), (then, then))

    def test_the_last_file_is_left_until_it_has_settled(self, sim, tmp_path, reads):
        self.age(sim, 7200)
        newest = monthly_path(sim, 2000, 4)
        os.utime(newest, None)

        folder = run(sim, tmp_path / "out")

        info = sim_monitor.load(folder)
        assert len(kept(folder)) == 3
        assert os.path.basename(newest) in info["left_out"]
        assert info["variables"][0]["files"]["found"] == 3

    def test_a_closed_netcdf4_file_has_not_an_hour_to_wait(self, sim, tmp_path):
        """Its header says it is closed, so a couple of minutes will do"""
        self.age(sim, sim_monitor.SETTLE + 60)

        folder = run(sim, tmp_path / "out")

        assert len(kept(folder)) == 4
        assert sim_monitor.load(folder)["left_out"] == []

    def test_a_file_that_was_not_closed_is_left_however_old(self, sim, tmp_path):
        newest = monthly_path(sim, 2000, 4)
        with open(newest, "ab") as file:
            file.write(b"\0" * 512)
        self.age(sim, 7200)

        folder = run(sim, tmp_path / "out")

        assert len(kept(folder)) == 3
        assert os.path.basename(newest) in sim_monitor.load(folder)["left_out"]

    def test_it_is_read_once_it_is_finished(self, sim, tmp_path, reads):
        self.age(sim, 7200)
        newest = monthly_path(sim, 2000, 4)
        os.utime(newest, None)
        run(sim, tmp_path / "out")
        del reads[:]
        # only it is older now: a file whose time of change differs is read again
        then = time.time() - 7200
        os.utime(newest, (then, then))

        folder = run(sim, tmp_path / "out")

        assert reads == [(os.path.basename(newest), ["temperature"])]
        assert len(kept(folder)) == 4


class TestItKeepsGoing:
    def test_a_file_finished_while_it_waits_is_read_at_the_next_look(self, sim, tmp_path, reads, monkeypatch):
        waits = []

        def sleep(seconds):
            waits.append(seconds)
            if len(waits) == 1:
                add_month(sim, 2000, 5)
            elif len(waits) == 3:
                raise KeyboardInterrupt

        monkeypatch.setattr(sim_monitor.time, "sleep", sleep)

        folder = run(sim, tmp_path / "out", watch=True, interval=7)

        assert waits == [7.0, 7.0, 7.0]
        assert [name for name, _ in reads][-1] == os.path.basename(monthly_path(sim, 2000, 5))
        assert len(reads) == 5
        assert len(kept(folder)) == 5
        assert sim_monitor.load(folder)["state"] == sim_monitor.STOPPED

    def test_it_waits_for_a_run_that_has_written_nothing_yet(self, tmp_path, monkeypatch):
        sim = str(tmp_path / "sim")
        os.makedirs(sim)
        waits = []

        def sleep(seconds):
            waits.append(seconds)
            if len(waits) == 2:
                add_month(sim, 2000, 1)
            elif len(waits) == 4:
                raise KeyboardInterrupt

        monkeypatch.setattr(sim_monitor.time, "sleep", sleep)

        folder = run(sim, tmp_path / "out", watch=True, interval=3)

        assert len(kept(folder)) == 1

    def test_without_watching_a_run_with_no_output_is_an_error(self, tmp_path):
        sim = str(tmp_path / "sim")
        os.makedirs(sim)

        with pytest.raises(ValueError, match="No finished output file"):
            run(sim, tmp_path / "out")

    def test_the_window_is_told_how_far_it_has_got(self, sim, tmp_path):
        from oceanval import prompts

        told = []
        with prompts.told_by(told.append):
            run(sim, tmp_path / "out")

        news = [one for one in told if one.get("kind") == "monitor"]
        last = news[-1]
        assert last["state"] == sim_monitor.STOPPED
        assert last["variables"] == [
            {
                "key": "temperature", "name": "Temperature", "time_res": "monthly", "found": 4, "read": 4,
                "failed": 0, "reading": False, "latest": "2000-04-15T12:00:00", "status": "ok", "reason": "",
            }
        ]
        assert any(one["state"] == sim_monitor.READING and one["variables"][0]["reading"] for one in news)
        json.dumps(news)


class TestBeingStopped:
    def test_a_stop_is_raised_once_however_many_are_sent(self):
        """timeout, and some schedulers, send SIGTERM twice: the second came
        while the monitor was saving, and ended it with a traceback"""
        import signal

        before = signal.getsignal(signal.SIGTERM)
        with sim_monitor._stopped_cleanly():
            with pytest.raises(sim_monitor._Stop):
                os.kill(os.getpid(), signal.SIGTERM)
                time.sleep(5)
            # while it stops
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(0.05)
        assert signal.getsignal(signal.SIGTERM) is before

    def test_stopped_while_it_waits_it_says_so_and_keeps_what_it_read(self, sim, tmp_path, monkeypatch):
        import signal

        really_sleep = time.sleep

        def stop_me(seconds):
            os.kill(os.getpid(), signal.SIGTERM)
            really_sleep(5)

        monkeypatch.setattr(sim_monitor.time, "sleep", stop_me)

        folder = run(sim, tmp_path / "out", watch=True, interval=60)

        info = sim_monitor.load(folder)
        assert info["state"] == sim_monitor.STOPPED
        assert len(kept(folder)) == 4


class TestTheArguments:
    def test_cores_must_be_given(self, sim, tmp_path):
        with pytest.raises(ValueError, match="cores"):
            run(sim, tmp_path / "out", cores=None)

    def test_a_directory_that_is_not_there(self, tmp_path):
        with pytest.raises(ValueError, match="no directory"):
            run(str(tmp_path / "nowhere"), tmp_path / "out")

    def test_no_variables(self, sim, tmp_path):
        with pytest.raises(ValueError, match="variables"):
            run(sim, tmp_path / "out", variables={})

    def test_a_variable_the_output_does_not_hold(self, sim, tmp_path):
        with pytest.raises(ValueError, match="Oxygen: .*O2_o"):
            run(sim, tmp_path / "out", variables={"Oxygen": "O2_o"})

    def test_names_too_alike_to_tell_apart(self, sim, tmp_path):
        with pytest.raises(ValueError, match="too alike"):
            run(sim, tmp_path / "out", variables={"Sea temp": "votemper", "sea_temp": "vosaline"})

    def test_files_that_do_not_hold_the_variable(self, sim, tmp_path):
        with pytest.raises(ValueError, match="Temperature: no files '5d' hold it"):
            run(sim, tmp_path / "out", files={"Temperature": "5d"})

    def test_files_for_a_variable_not_asked_for(self, sim, tmp_path):
        with pytest.raises(ValueError, match="not in variables"):
            run(sim, tmp_path / "out", files={"Salinity": "1d"})

    @pytest.mark.parametrize("interval", [0, -5, "often", True])
    def test_an_interval_that_is_not_a_time(self, sim, tmp_path, interval):
        with pytest.raises(ValueError, match="interval"):
            run(sim, tmp_path / "out", interval=interval)

    def test_a_name_another_monitor_has_in_the_history_is_refused_before_anything_is_read(self, sim, tmp_path, monkeypatch, reads):
        from oceanval import user_cache

        monkeypatch.setenv("OCEANVALCACHE", str(tmp_path / "oceanvalcache"))
        other = tmp_path / "other" / sim_monitor.FOLDER / sim_monitor.REPORT_LINK
        other.parent.mkdir(parents=True)
        other.write_text("a report")
        assert user_cache.record_history("monitor", "North Sea run", str(other)) == (True, "")
        with pytest.raises(ValueError, match="name: The name 'North Sea run' is already used in your history"):
            run(sim, tmp_path / "out", name="north sea run")
        with pytest.raises(ValueError, match="name must be text"):
            run(sim, tmp_path / "out", name=3)
        assert reads == [] and not (tmp_path / "out" / sim_monitor.FOLDER).exists()

    def test_a_name_is_kept_only_once_there_is_a_report(self, sim, tmp_path, monkeypatch):
        """With report=False there is nothing for the history to open, so nothing is kept."""
        from oceanval import user_cache

        monkeypatch.setenv("OCEANVALCACHE", str(tmp_path / "oceanvalcache"))
        run(sim, tmp_path / "out", name="North Sea run")
        assert user_cache.history("monitor") == []

    @pytest.mark.parametrize("bounds, said", [
        ({"Salinity": (0, 40)}, "not in variables"),
        ({"Temperature": (5, 1)}, "below its highest"),
        ({"Temperature": 5}, "(lowest, highest)"),
        (["Temperature"], "bounds must be"),
    ])
    def test_bounds_that_cannot_be_used_are_refused_before_anything_is_read(self, sim, tmp_path, reads, bounds, said):
        with pytest.raises(ValueError, match=re.escape(said)):
            run(sim, tmp_path / "out", bounds=bounds)
        assert reads == []

    def test_names_oceanval_knows(self):
        assert sim_monitor.preset_of("Temperature") == "temperature"
        assert sim_monitor.preset_of(" salinity ") == "salinity"
        assert sim_monitor.preset_of("Sea surface height") == "ssh"
        assert sim_monitor.preset_of("My tracer") is None
