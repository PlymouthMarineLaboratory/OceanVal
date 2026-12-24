"""Model times in forms CF allows that xarray and cftime refuse, read as the
viewer reads them (oceanval.viewer_times, oceanval.cf_times): matchup's index
of the files' times, the time resolution, the vertical axis, the check of
time means' stamps and the years of the output.

The World Ocean Atlas 2023 dates its monthly climatology in months since
1965-01-01 (January is 336.5, 1993-01-16 12:00), which xarray cannot decode
in the standard calendar. Each file is written here with xarray, its times as
numbers with units, and the dates expected are worked out by hand."""

import json
import os

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from oceanval import matchall, output_years, time_stamps, viewer_times


def write(path, values, units, calendar=None, depths=(0.0, 5.0, 10.0), bounds=None):
    """A file of n_an(time, depth, lat, lon) whose times are values in units."""
    values = np.asarray(values, dtype="float64")
    attrs = {"units": units, "standard_name": "time", "axis": "T"}
    if calendar:
        attrs["calendar"] = calendar
    data = {
        "n_an": (
            ("time", "depth", "lat", "lon"),
            np.arange(len(values) * len(depths) * 4 * 5, dtype="float32").reshape(len(values), len(depths), 4, 5),
            {"units": "micromol kg-1", "cell_methods": "time: mean"},
        )
    }
    if bounds is not None:
        attrs["climatology"] = "climatology_bounds"
        data["climatology_bounds"] = (("time", "nbounds"), np.asarray(bounds, dtype="float64"))
    ds = xr.Dataset(
        data,
        coords={
            "time": ("time", values, attrs),
            "depth": ("depth", np.asarray(depths), {"units": "meters", "positive": "down", "axis": "Z", "standard_name": "depth"}),
            "lat": ("lat", np.linspace(50.5, 53.5, 4), {"units": "degrees_north", "standard_name": "latitude"}),
            "lon": ("lon", np.linspace(-4.5, -0.5, 5), {"units": "degrees_east", "standard_name": "longitude"}),
        },
    )
    ds.to_netcdf(path)
    return str(path)


def ymd(df):
    return list(zip(df.year.tolist(), df.month.tolist(), df.day.tolist()))


def test_xarray_cannot_decode_the_world_ocean_atlas_times(tmp_path):
    """Why this file exists: if xarray could, the old reading would do."""
    path = write(tmp_path / "woa.nc", [336.5], "months since 1965-01-01 00:00:00")
    with pytest.raises(ValueError):
        xr.open_dataset(path).close()


# (values, units, calendar, the (year, month, day) of each)
FORMS = {
    # a month is the calendar's: 336 months after January 1965 is January 1993, and half way through it the 16th, 12:00
    "months since": ([336.5, 337.5], "months since 1965-01-01 00:00:00", None, [(1993, 1, 16), (1993, 2, 15)]),
    # and a year twelve of its months
    "years since": ([28.0, 28.5], "years since 1965-01-01", None, [(1993, 1, 1), (1993, 7, 1)]),
    "weeks since": ([0.0, 1.0, 5.0], "weeks since 2000-01-01", None, [(2000, 1, 1), (2000, 1, 8), (2000, 2, 5)]),
    "360_day months": ([1.5], "months since 2000-01-01", "360_day", [(2000, 2, 16)]),
    "noleap days": ([58.0, 59.0], "days since 2001-01-01", "noleap", [(2001, 2, 28), (2001, 3, 1)]),
    "a time zone": ([23.0], "hours since 2000-01-01 00:00:00 -6:00", None, [(2000, 1, 2)]),
}


@pytest.mark.parametrize("form", list(FORMS))
def test_index_times_reads_every_form_without_cdo(tmp_path, monkeypatch, form):
    values, units, calendar, expected = FORMS[form]
    path = write(tmp_path / "out.nc", values, units, calendar)
    # nctoolkit (CDO) is the last resort, not needed here
    monkeypatch.setattr(matchall.nc, "open_data", lambda *args, **kwargs: pytest.fail("read by CDO"))

    times = matchall.index_times([path], workers=0)

    assert ymd(times[path]) == expected
    assert ymd(matchall._file_times(path)) == expected


def world_ocean_atlas(folder, months=range(1, 13)):
    """WOA23-like files, one a month in folder/1993, as the atlas names them."""
    os.makedirs(os.path.join(folder, "1993"), exist_ok=True)
    return [
        write(os.path.join(folder, "1993", f"woa23_all_n{month:02d}_01.nc"), [335.5 + month], "months since 1965-01-01 00:00:00")
        for month in months
    ]


def test_the_world_ocean_atlas_in_workers(tmp_path, monkeypatch):
    files = world_ocean_atlas(str(tmp_path))
    monkeypatch.setattr(matchall, "_INDEX_HEAD", (1, 0.0))
    monkeypatch.setattr(matchall, "_PARALLEL_FROM", 0.0)
    shared = []
    real = matchall._read_times_in_workers
    monkeypatch.setattr(
        matchall, "_read_times_in_workers", lambda paths, *args: shared.append(list(paths)) or real(paths, *args)
    )
    monkeypatch.setattr(matchall.nc, "open_data", lambda *args, **kwargs: pytest.fail("read by CDO"))

    times = matchall.index_times(files, workers=3)

    assert shared == [files[1:]]
    assert [ymd(times[path]) for path in files] == [
        [(1993, 1, 16)], [(1993, 2, 15)], [(1993, 3, 16)], [(1993, 4, 16)], [(1993, 5, 16)], [(1993, 6, 16)],
        [(1993, 7, 16)], [(1993, 8, 16)], [(1993, 9, 16)], [(1993, 10, 16)], [(1993, 11, 16)], [(1993, 12, 16)],
    ]


class TestTheViewersCache:
    def test_what_matchup_reads_is_kept_for_the_viewer(self, tmp_path, oceanvaltimes):
        files = world_ocean_atlas(str(tmp_path), [1, 2])
        matchall.index_times(files, workers=0)
        kept = json.loads(oceanvaltimes.read_text())["files"]
        assert set(kept) == {os.path.abspath(path) for path in files}
        assert viewer_times.load_cache(files)[files[0]]["times"] == ["1993-01-16 12:00:00"]

    def test_files_the_viewer_has_read_are_not_read_again(self, tmp_path, monkeypatch):
        files = world_ocean_atlas(str(tmp_path), [1, 2])
        # as the viewer keeps them
        viewer_times.save_cache({path: viewer_times.file_times(path) for path in files})
        monkeypatch.setattr(matchall.viewer_times, "file_times", lambda path: pytest.fail(f"{path} read again"))

        times = matchall.index_times(files, workers=0)

        assert [ymd(times[path]) for path in files] == [[(1993, 1, 16)], [(1993, 2, 15)]]

    def test_a_changed_file_is_read_again(self, tmp_path):
        [path] = world_ocean_atlas(str(tmp_path), [1])
        matchall.index_times([path], workers=0)
        write(path, [337.5, 338.5], "months since 1965-01-01 00:00:00")
        assert ymd(matchall.index_times([path], workers=0)[path]) == [(1993, 2, 15), (1993, 3, 16)]


def test_a_missing_time_is_read_by_nctoolkit(tmp_path, monkeypatch):
    """The viewer leaves a step without a time out, and matchup picks steps by
    their place in the file: nctoolkit says what each is."""
    import datetime

    path = write(tmp_path / "out.nc", [0.0, 9.969209968386869e36, 2.0], "days since 2000-01-01")

    class Opened:
        times = [datetime.datetime(2000, 1, 1), datetime.datetime(2000, 1, 2), datetime.datetime(2000, 1, 3)]

    monkeypatch.setattr(matchall.nc, "open_data", lambda *args, **kwargs: Opened())
    assert ymd(matchall.index_times([path], workers=0)[path]) == [(2000, 1, 1), (2000, 1, 2), (2000, 1, 3)]


def test_the_vertical_axis_of_the_world_ocean_atlas(tmp_path):
    [path] = world_ocean_atlas(str(tmp_path), [1])
    assert matchall._vertical_coordinates(path, "n_an") == ["depth"]
    assert matchall.is_z_up(path, "n_an") is False
    assert matchall._header_levels(path, "n_an") == [0.0, 5.0, 10.0]


def test_time_stamps_reads_the_world_ocean_atlas(tmp_path):
    # its climatology bounds: January of 1965 to February of 2022, as months since 1965
    path = write(
        tmp_path / "woa.nc", [336.5], "months since 1965-01-01 00:00:00", bounds=[[0.0, 685.0]]
    )
    found = time_stamps._read(path, "n_an")
    assert [(x.year, x.month, x.day, x.hour) for x in found["times"]] == [(1993, 1, 16, 12)]
    assert [(x.year, x.month, x.day) for x in found["upper"]] == [(2022, 2, 1)]
    assert found["has_bounds"]


@pytest.mark.parametrize("form", list(FORMS))
def test_the_years_of_the_output(tmp_path, form):
    values, units, calendar, expected = FORMS[form]
    path = write(tmp_path / "out.nc", values, units, calendar)
    assert output_years.file_years(path) == [expected[0][0], expected[-1][0]]


@pytest.fixture(scope="module")
def matched(tmp_path_factory):
    """WOA23-like files as model output in a gridded matchup, against the same
    values as observations (dated in days, which every reader knows)."""
    import oceanval

    here = os.getcwd()
    folder = tmp_path_factory.mktemp("woa_sim")
    files = world_ocean_atlas(str(folder / "sim"))
    obs = xr.concat([xr.open_dataset(path, decode_times=False).isel(depth=0) for path in files], "time")
    days = (pd.to_datetime([f"1993-{month:02d}-15" for month in range(1, 13)]) - pd.Timestamp("1990-01-01")).days
    obs = obs.assign_coords(time=("time", days.astype("float64"), {"units": "days since 1990-01-01", "standard_name": "time"}))
    obs.to_netcdf(folder / "obs.nc")
    os.chdir(folder)
    try:
        # CDO is not asked for the model's times
        read_by_cdo = []
        real = matchall._read_times

        def spy(ff, fvcom, time_name, read=None):
            found = matchall._viewer_times(viewer_times.file_times(ff) if read is None else read, time_name)
            if found is None:
                read_by_cdo.append(ff)
            return real(ff, fvcom, time_name, read)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(matchall, "_read_times", spy)
            oceanval.reset()
            oceanval.add_gridded_comparison(
                name="nitrate",
                obs_path=str(folder / "obs.nc"),
                model_variable="n_an",
                obs_variable="n_an",
                source="woa",
                climatology=False,
            )
            oceanval.matchup("sim", ask=False, n_dirs_down=1, cores=1, start=1993, end=1993, thickness="z_level")
        from oceanval.quiet_nc import nc

        ds = nc.open_data("oceanval_matchups/gridded/nitrate/woa_nitrate_surface.nc", checks=False)
        yield {"times": ds.times, "read_by_cdo": read_by_cdo}
    finally:
        os.chdir(here)


def test_the_world_ocean_atlas_as_a_simulation_every_month_is_matched_up(matched):
    assert [(x.year, x.month) for x in matched["times"]] == [(1993, month) for month in range(1, 13)]


def test_the_world_ocean_atlas_as_a_simulation_no_model_times_were_read_by_cdo(matched):
    assert matched["read_by_cdo"] == []
