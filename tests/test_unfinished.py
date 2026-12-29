"""Files still being written by a simulation that is running are left out
(oceanval.unfinished): only the last file of each stream is looked at, and it
is left out if it changed in the last hour or, being netCDF-4, has not been
closed."""

import os
import time

import netCDF4
import numpy as np
import pytest
import xarray as xr

from oceanval import unfinished
from oceanval.create_recipes import simulation_paths

HOUR = 3600


@pytest.fixture(autouse=True)
def an_hour(monkeypatch):
    """conftest.py turns the hour off for the other tests, whose files are written just before they are read."""
    monkeypatch.setenv(unfinished.QUIET_ENV, str(HOUR))


def write(path, fmt="NETCDF4"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    xr.Dataset({"thetao": (("time", "y", "x"), np.random.rand(2, 3, 4).astype("f4"))}).to_netcdf(path, format=fmt)
    return str(path)


def age(path, seconds=2 * HOUR):
    then = time.time() - seconds
    os.utime(path, (then, then))
    return path


def stream(folder, name="sim_1m_{}_grid_T.nc", years=(2000, 2001, 2002)):
    """A stream of files, a year each, the oldest first."""
    return [write(os.path.join(folder, name.format(year))) for year in years]


class TestOneFile:
    def test_a_closed_netcdf4_file_an_hour_old_is_finished(self, tmp_path):
        path = age(write(tmp_path / "a.nc"))
        assert unfinished._closed(path, os.path.getsize(path)) is True
        assert not unfinished.is_unfinished(path)

    def test_a_file_changed_in_the_last_hour_is_unfinished(self, tmp_path):
        path = write(tmp_path / "a.nc")
        assert unfinished.is_unfinished(path)
        assert not unfinished.is_unfinished(age(path, HOUR + 60))

    @pytest.mark.parametrize("change", ["longer", "shorter"])
    def test_a_netcdf4_file_not_the_length_its_header_says_is_unfinished_however_old(self, tmp_path, change):
        """A file still open (written to past the end its superblock was last
        given) or half copied."""
        path = write(tmp_path / "a.nc")
        size = os.path.getsize(path)
        if change == "longer":
            with open(path, "ab") as opened:
                opened.write(b"\0" * 4096)
        else:
            os.truncate(path, size // 2)
        age(path)
        assert unfinished._closed(path, os.path.getsize(path)) is False
        assert unfinished.is_unfinished(path)

    def test_a_netcdf4_file_open_for_writing_is_unfinished_until_it_is_closed(self, tmp_path):
        path = str(tmp_path / "a.nc")
        ds = netCDF4.Dataset(path, "w")
        try:
            ds.createDimension("time", None)
            ds.createDimension("x", 100)
            values = ds.createVariable("thetao", "f4", ("time", "x"))
            for step in range(5):
                values[step] = np.random.rand(100)
            ds.sync()
            values[5] = np.random.rand(100)
            # not the hour: the header
            age(path)
            assert unfinished._closed(path, os.path.getsize(path)) is False
            assert unfinished.is_unfinished(path)
        finally:
            ds.close()
        assert not unfinished.is_unfinished(age(path))

    def test_a_netcdf3_file_is_known_by_its_time_alone(self, tmp_path):
        path = write(tmp_path / "a.nc", fmt="NETCDF3_CLASSIC")
        assert unfinished._closed(path, os.path.getsize(path)) is None
        assert unfinished.is_unfinished(path)
        assert not unfinished.is_unfinished(age(path))

    def test_an_empty_file_or_one_that_is_not_netcdf_is_known_by_its_time_alone(self, tmp_path):
        """An hour old, it is broken rather than being written, and is left
        for the checks that say so (the window's `cdo sinfo`)."""
        empty = tmp_path / "empty.nc"
        empty.write_bytes(b"")
        other = tmp_path / "other.nc"
        other.write_bytes(b"not netCDF at all" * 10)
        for path in (str(empty), str(other)):
            assert unfinished._closed(path, os.path.getsize(path)) is None
            assert unfinished.is_unfinished(path)
            assert not unfinished.is_unfinished(age(path))
        assert unfinished.is_unfinished(str(tmp_path / "gone.nc"))

    def test_a_netcdf4_file_that_stops_inside_its_header_is_unfinished_however_old(self, tmp_path):
        path = age(_cut(write(tmp_path / "a.nc"), 20))
        assert unfinished._closed(path, os.path.getsize(path)) is False
        assert unfinished.is_unfinished(path)

    def test_the_hour_is_the_environments_if_it_gives_one(self, monkeypatch):
        assert unfinished.quiet() == HOUR
        monkeypatch.setenv(unfinished.QUIET_ENV, "0")
        assert unfinished.quiet() == 0
        monkeypatch.delenv(unfinished.QUIET_ENV)
        assert unfinished.quiet() == unfinished.QUIET == 3600


class TestStreams:
    def test_only_the_last_file_of_a_stream_is_left_out(self, tmp_path):
        """A run copied in a moment ago: every file is new, but only the last
        of each stream can still be being written."""
        grid = stream(tmp_path)
        tracers = stream(tmp_path, "sim_1m_{}_ptrc_T.nc")
        kept, left_out = unfinished.split(sorted(grid + tracers))
        assert left_out == sorted([grid[-1], tracers[-1]])
        assert kept == sorted(grid[:-1] + tracers[:-1])

    def test_a_finished_run_loses_nothing(self, tmp_path):
        paths = [age(path) for path in stream(tmp_path)]
        assert unfinished.split(paths) == (paths, [])

    def test_one_file_a_stream_is_looked_at(self, tmp_path, monkeypatch):
        """It is quick: one stat (and one read of 64 bytes) a stream, however many files it has."""
        paths = [age(path) for path in stream(tmp_path, years=range(2000, 2012))]
        paths += [age(path) for path in stream(tmp_path, "sim_1d_{}_grid_T.nc", years=range(2000, 2012))]
        stats = []
        real = os.stat

        def counted(path, *args, **kwargs):
            stats.append(path)
            return real(path, *args, **kwargs)

        monkeypatch.setattr(unfinished.os, "stat", counted)
        assert unfinished.split(sorted(paths)) == (sorted(paths), [])
        assert len(stats) == 2

    def test_a_few_files_are_all_kept_and_none_is_looked_at(self, tmp_path, monkeypatch):
        """What the visualizer asks for (unfinished.FEW); nothing else does."""
        paths = stream(tmp_path, years=range(2000, 2011))
        assert unfinished.FEW == 10
        assert unfinished.split(paths, few=10) == (paths[:-1], paths[-1:])
        assert simulation_paths(str(tmp_path), 0, few=10) == paths[:-1]
        # one file alone is still looked at by default
        assert unfinished.split(paths[:1]) == ([], paths[:1])
        monkeypatch.setattr(unfinished, "is_unfinished", lambda *_: pytest.fail("a file was looked at"))
        assert unfinished.split(paths[:10], few=10) == (paths[:10], [])

    def test_the_last_month_of_a_year_and_month_layout_is_left_out(self, tmp_path):
        paths = []
        for year in (2000, 2001):
            for month in (1, 2, 12):
                paths.append(age(write(tmp_path / str(year) / f"{month:02d}" / f"amm7_1d_{year}{month:02d}01_{year}{month:02d}28_grid_T.nc")))
        os.utime(paths[-1])
        assert simulation_paths(str(tmp_path), 2) == paths[:-1]
        assert simulation_paths(str(tmp_path), 2, skip_unfinished=False) == paths

    def test_the_file_filters_are_applied_after(self, tmp_path):
        """Whether a file is being written is the file's, whatever the filters keep."""
        paths = stream(tmp_path)
        for path in paths[:-1]:
            age(path)
        assert simulation_paths(str(tmp_path), 0, require=["2002"]) == []
        assert simulation_paths(str(tmp_path), 0, require=["2001"]) == [paths[1]]

    def test_the_files_left_out_are_named(self, tmp_path):
        assert unfinished.told([]) is None
        assert unfinished.told(["/a/b.nc"]) == "1 file still being written is left out: b.nc"
        names = [f"/a/f{n}.nc" for n in range(7)]
        assert unfinished.told(names) == (
            "7 files still being written are left out: f0.nc, f1.nc, f2.nc, f3.nc, f4.nc and 2 more"
        )


class TestAMatchupReadsWhatWasThereWhenItStarted:
    def test_only_the_files_kept_are_used_and_only_in_their_simulation(self, tmp_path, monkeypatch):
        from oceanval.session import session_info

        monkeypatch.setitem(session_info, "usable", None)
        sim = tmp_path / "sim"
        kept = [str(sim / "a.nc"), str(sim / "b.nc")]
        assert unfinished.usable(kept + [str(sim / "c.nc")]) == kept + [str(sim / "c.nc")]
        unfinished.freeze(str(sim) + os.sep, kept)
        # a file written since, or left out, is not read; another simulation's files are not its business
        assert unfinished.usable(kept + [str(sim / "c.nc"), str(tmp_path / "other" / "d.nc")]) == kept + [
            str(tmp_path / "other" / "d.nc")
        ]
        # matchall's globs give paths as they were built: a doubled separator is the same file
        assert unfinished.usable([str(sim) + "//a.nc"]) == [str(sim) + "//a.nc"]


def _cut(path, size=2000):
    """path, as far as a copy (or a model's first write) had got: its first size bytes."""
    os.truncate(path, size)
    return str(path)


class TestTheRunsLeaveThemOut:
    def test_a_matchup_reads_round_a_file_being_written(self, tmp_path, monkeypatch, capsys):
        """The file a running model is writing cannot be read: without being
        left out, it can stop the matchup ("No netCDF files found with any of
        the model variables", when the variables are looked for in its
        directory)."""
        import shutil

        import oceanval

        source = os.path.abspath(os.path.join("data", "ukesm", "1950", "ukesm_subset_tos.nc"))
        sim = tmp_path / "sim"
        for year in ("1950", "1951"):
            (sim / year).mkdir(parents=True)
            shutil.copy(source, sim / year / "ukesm_subset_tos.nc")
        age(str(sim / "1950" / "ukesm_subset_tos.nc"))
        # an hour old: it is the header that tells
        age(_cut(sim / "1951" / "ukesm_subset_tos.nc"))
        monkeypatch.chdir(tmp_path)
        oceanval.reset()
        oceanval.add_gridded_comparison(
            name="temperature", obs_path=source, model_variable="tos", obs_variable="tos", source="foo",
            climatology=False,
        )
        oceanval.matchup(str(sim), ask=False, n_dirs_down=1, cores=1, start=1950, end=1950)
        assert "1 file still being written is left out: ukesm_subset_tos.nc" in capsys.readouterr().out
        assert os.path.exists("oceanval_matchups/gridded/temperature/foo_temperature_surface.nc")

    def test_analyze_finds_the_streams_without_them(self, tmp_path):
        from simulations import write_simulation

        from oceanval import analysis

        write_simulation(tmp_path, tracers=True)
        for path in tmp_path.rglob("*.nc"):
            age(str(path))
        _cut(tmp_path / "2012" / "01" / "nemo_1m_20120101_20120131_ptrc_T.nc")
        found = {stream["pattern"]: stream["files"] for stream in analysis.streams(str(tmp_path), 2)}
        assert [os.path.basename(path) for path in found["nemo_1m_**_**_ptrc_T.nc"]] == [
            "nemo_1m_20110101_20110131_ptrc_T.nc"
        ]
        assert len(found["nemo_1m_**_**_grid_T.nc"]) == 2
