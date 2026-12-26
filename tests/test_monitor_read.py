"""What the simulation monitor reads from a file (oceanval.monitor_read): the
surface mean, every cell counting the same, and the minimum and maximum over
every level and cell, of each time step. The files are written here and the
numbers expected are worked out with numpy on what was written."""

import glob
import os
import sys

import netCDF4
import numpy as np
import pytest
import xarray as xr

from oceanval import model_expr, monitor_read

sys.path.insert(0, os.path.dirname(__file__))

STEPS, LEVELS, ROWS, COLUMNS = 3, 4, 5, 6


def ocean(seed=0, land=True):
    """Values on (time, level, y, x), NaN where there is no sea: a column of
    land, and a sea bed that is shallower to the east."""
    rng = np.random.default_rng(seed)
    values = rng.normal(10.0, 3.0, (STEPS, LEVELS, ROWS, COLUMNS))
    if land:
        values[:, :, 0, 0] = np.nan
        values[:, 2:, :, 4:] = np.nan
        values[:, 3:, :, 2:] = np.nan
    return values


def write(
    path,
    variables,
    fill=1e20,
    fmt="NETCDF4",
    positive="down",
    depths=(0.5, 1.5, 3.0, 6.0),
    zlib=False,
    calendar="standard",
    dtype="f4",
    z_coordinate=True,
):
    """A model file of variables ({name: values on (time, level, y, x) or
    (time, y, x), NaN where missing}), written with fill for the missing."""
    with netCDF4.Dataset(path, "w", format=fmt) as ds:
        ds.createDimension("time_counter", None)
        ds.createDimension("deptht", LEVELS)
        ds.createDimension("y", ROWS)
        ds.createDimension("x", COLUMNS)
        time = ds.createVariable("time_counter", "f8", ("time_counter",))
        time.units = "days since 2000-01-01 00:00:00"
        time.calendar = calendar
        time[:] = np.arange(STEPS) + 0.5
        if z_coordinate:
            depth = ds.createVariable("deptht", "f4", ("deptht",))
            if positive is not None:
                depth.positive = positive
            depth[:] = np.asarray(depths)
        for name, values in variables.items():
            dims = ("time_counter", "deptht", "y", "x") if values.ndim == 4 else ("time_counter", "y", "x")
            options = {"zlib": True, "chunksizes": (1,) + values.shape[1:]} if zlib else {}
            variable = ds.createVariable(name, dtype, dims, fill_value=fill, **options)
            variable.set_auto_maskandscale(False)
            variable.units = "degC"
            variable[:] = np.where(np.isnan(values), fill, values).astype(dtype)
    return str(path)


def spec(parts, tree=None, levels=LEVELS, surface=(monitor_read.LEVEL, 0), as_missing=None, key="it"):
    return {
        "key": key, "parts": list(parts), "tree": tree, "levels": levels,
        "surface": None if surface is None else list(surface), "as_missing": as_missing,
    }


def rows_of(path, *args, **kwargs):
    found = monitor_read.read(path, [spec(*args, **kwargs)])["it"]
    assert "error" not in found, found
    return found["rows"]


def as_written(values, dtype="f4"):
    return values.astype(dtype).astype("f8")


def expected(values, surface=0, dtype="f4"):
    """(mean of the surface level, minimum, maximum, cells) of each step."""
    values = as_written(values, dtype)
    return [
        (
            float(np.nanmean(step[surface] if step.ndim == 3 else step)),
            float(np.nanmin(step)),
            float(np.nanmax(step)),
            int(np.count_nonzero(~np.isnan(step))),
        )
        for step in values
    ]


def check(rows, wanted):
    assert len(rows) == len(wanted)
    for row, (mean, low, high, cells) in zip(rows, wanted):
        assert row["mean"] == pytest.approx(mean, rel=1e-12)
        assert row["min"] == low
        assert row["max"] == high
        assert row["cells"] == cells
        assert row["nonfinite"] == 0


class TestTheNumbers:
    def test_the_surface_mean_and_the_extremes_of_every_level(self, tmp_path):
        values = ocean()
        # the extremes are below the surface, where a surface statistic would miss them
        values[1, 2, 3, 1] = 99.0
        values[2, 1, 2, 2] = -42.0
        path = write(tmp_path / "t.nc", {"votemper": values})

        rows = rows_of(path, ["votemper"])

        check(rows, expected(values))
        assert rows[1]["max"] == 99.0 and rows[2]["min"] == -42.0
        assert [row["step"] for row in rows] == [0, 1, 2]
        assert [row["time"] for row in rows] == ["2000-01-01T12:00:00", "2000-01-02T12:00:00", "2000-01-03T12:00:00"]

    def test_every_cell_counts_the_same_in_the_mean(self, tmp_path):
        """No cell areas: the mean is the plain mean of the surface's cells with values"""
        values = ocean()
        path = write(tmp_path / "t.nc", {"votemper": values})

        row = rows_of(path, ["votemper"])[0]

        surface = as_written(values)[0, 0]
        assert row["mean"] == pytest.approx(surface[~np.isnan(surface)].sum() / np.count_nonzero(~np.isnan(surface)))

    @pytest.mark.parametrize("fill", [1e20, -2e20, -999.0])
    def test_the_files_missing_value_is_left_out_whatever_it_is(self, tmp_path, fill):
        values = ocean()
        path = write(tmp_path / "t.nc", {"votemper": values}, fill=fill)

        check(rows_of(path, ["votemper"]), expected(values))

    def test_a_file_whose_missing_value_is_nan(self, tmp_path):
        values = ocean()
        path = str(tmp_path / "t.nc")
        xr.Dataset(
            {"votemper": (("time_counter", "deptht", "y", "x"), values.astype("f4"))},
            coords={
                "time_counter": ("time_counter", np.arange(STEPS) + 0.5, {"units": "days since 2000-01-01"}),
                "deptht": ("deptht", [0.5, 1.5, 3.0, 6.0], {"positive": "down"}),
            },
        ).to_netcdf(path)

        check(rows_of(path, ["votemper"]), expected(values))

    def test_a_range_treated_as_missing(self, tmp_path):
        """A model that writes 0 on land: its zeros are neither in the mean nor the minimum"""
        values = ocean()
        zeros = np.where(np.isnan(values), 0.0, values)
        path = write(tmp_path / "t.nc", {"votemper": zeros})

        with_zeros = rows_of(path, ["votemper"])
        without = rows_of(path, ["votemper"], as_missing=[0.0, 0.0])

        assert with_zeros[0]["cells"] == values[0].size
        check(without, expected(values))

    def test_a_variable_with_no_levels_is_its_own_surface(self, tmp_path):
        values = ocean()[:, 0]
        path = write(tmp_path / "t.nc", {"zos": values})

        check(rows_of(path, ["zos"], levels=1, surface=None), expected(values))

    def test_a_classic_netcdf_file(self, tmp_path):
        values = ocean()
        path = write(tmp_path / "t.nc", {"votemper": values}, fmt="NETCDF3_CLASSIC")

        with open(path, "rb") as file:
            assert file.read(3) == b"CDF"
        check(rows_of(path, ["votemper"]), expected(values))

    def test_compressed_chunks_of_a_time_step_each(self, tmp_path):
        """As XIOS writes them"""
        values = ocean()
        path = write(tmp_path / "t.nc", {"votemper": values}, zlib=True)

        check(rows_of(path, ["votemper"]), expected(values))

    def test_a_360_day_calendar(self, tmp_path):
        path = write(tmp_path / "t.nc", {"votemper": ocean()}, calendar="360_day")
        with netCDF4.Dataset(path, "a") as ds:
            ds["time_counter"][:] = [58.5, 59.5, 60.5]

        times = [row["time"] for row in rows_of(path, ["votemper"])]

        assert times == ["2000-02-29T12:00:00", "2000-02-30T12:00:00", "2000-03-01T12:00:00"]

    def test_a_missing_value_the_file_does_not_declare_is_left_out(self, tmp_path):
        # eORCA1's sea surface height has 1e34 in cells its _FillValue (1e20) does not cover
        values = ocean()
        path = write(tmp_path / "t.nc", {"votemper": values})
        with netCDF4.Dataset(path, "a") as ds:
            ds["votemper"].set_auto_maskandscale(False)
            ds["votemper"][:, :, 2, 2] = 1.0e34
            ds["votemper"][1, 0, 1, 1] = -9.0e19
        left = values.copy()
        left[:, :, 2, 2] = np.nan
        left[1, 0, 1, 1] = np.nan
        # every level of the column holds it, the ones below the sea bed too
        column = values.shape[1]

        rows = rows_of(path, ["votemper"])

        assert [row["nonfinite"] for row in rows] == [column, column + 1, column]
        wanted = expected(left)
        for row, (mean, low, high, _) in zip(rows, wanted):
            assert row["mean"] == pytest.approx(mean)
            assert (row["min"], row["max"]) == (low, high)
            assert row["max"] < 1e19

    def test_a_huge_part_of_a_sum_is_left_out(self, tmp_path):
        values = ocean()
        other = ocean() + 1
        path = write(tmp_path / "t.nc", {"a": values, "b": other})
        with netCDF4.Dataset(path, "a") as ds:
            ds["b"].set_auto_maskandscale(False)
            ds["b"][:, 0, 2, 2] = 1.0e34

        rows = rows_of(path, ["a", "b"], tree=model_expr.tree("a+b"))

        assert all(row["max"] < 1e19 for row in rows)
        assert [row["nonfinite"] for row in rows] == [1, 1, 1]

    def test_values_that_are_not_finite_are_counted_and_left_out(self, tmp_path):
        values = ocean()
        path = write(tmp_path / "t.nc", {"votemper": values})
        with netCDF4.Dataset(path, "a") as ds:
            ds["votemper"].set_auto_maskandscale(False)
            ds["votemper"][1, 0, 2, 2] = np.inf
            ds["votemper"][1, 1, 2, 2] = np.nan
        left = values.copy()
        left[1, 0, 2, 2] = left[1, 1, 2, 2] = np.nan

        rows = rows_of(path, ["votemper"])

        assert [row["nonfinite"] for row in rows] == [0, 2, 0]
        wanted = expected(left)
        assert rows[1]["mean"] == pytest.approx(wanted[1][0])
        assert (rows[1]["min"], rows[1]["max"]) == wanted[1][1:3]
        # the cells still count as having a value
        assert rows[1]["cells"] == rows[0]["cells"]

    def test_a_step_with_no_values_has_no_numbers(self, tmp_path):
        values = ocean()
        values[1] = np.nan
        path = write(tmp_path / "t.nc", {"votemper": values})

        row = rows_of(path, ["votemper"])[1]

        assert (row["mean"], row["min"], row["max"], row["cells"]) == (None, None, None, 0)

    def test_a_variable_not_in_the_file_is_an_error_of_its_own(self, tmp_path):
        path = write(tmp_path / "t.nc", {"votemper": ocean()})

        found = monitor_read.read(path, [spec(["votemper"], key="a"), spec(["nothing"], key="b")])

        assert len(found["a"]["rows"]) == STEPS
        assert "error" in found["b"]

    def test_a_file_that_cannot_be_opened(self, tmp_path):
        path = tmp_path / "t.nc"
        path.write_bytes(b"\x89HDF\r\n\x1a\n" + b"not really")

        answer = monitor_read.read_task((str(path), [spec(["votemper"])]))

        assert answer[0] == str(path) and answer[1] is None and answer[2]


class TestSumsAndFormulas:
    def test_a_sum_of_model_variables(self, tmp_path):
        a, b = ocean(1), ocean(2)
        path = write(tmp_path / "t.nc", {"P1_Chl": a, "P2_Chl": b})

        rows = rows_of(path, ["P1_Chl", "P2_Chl"], tree=model_expr.tree("P1_Chl+P2_Chl"))

        check(rows, expected(as_written(a) + as_written(b), dtype="f8"))

    def test_a_formula_of_model_variables(self, tmp_path):
        a, b = ocean(1), ocean(2)
        path = write(tmp_path / "t.nc", {"a": a, "b": b})

        rows = rows_of(path, ["a", "b"], tree=model_expr.tree("2*a-b/4"))

        check(rows, expected(2 * as_written(a) - as_written(b) / 4, dtype="f8"))

    def test_a_cell_missing_in_one_part_is_missing(self, tmp_path):
        a, b = ocean(1), ocean(2)
        b[:, :, 2, 1] = np.nan
        path = write(tmp_path / "t.nc", {"a": a, "b": b})

        rows = rows_of(path, ["a", "b"], tree=model_expr.tree("a+b"))

        check(rows, expected(as_written(a) + as_written(b), dtype="f8"))


class TestTheSurface:
    """The surface is never taken to be the first level: the axis says which end it is"""

    def test_depths_positive_down_start_at_the_surface(self, tmp_path):
        path = write(tmp_path / "t.nc", {"votemper": ocean()})

        assert monitor_read.surface_plan(path, ["votemper"], LEVELS) == [monitor_read.LEVEL, 0]

    def test_output_with_its_first_level_at_the_bottom(self, tmp_path):
        values = ocean()
        right_way = write(tmp_path / "down.nc", {"votemper": values})
        upside_down = write(
            tmp_path / "up.nc", {"votemper": values[:, ::-1]}, positive="up", depths=(-6.0, -3.0, -1.5, -0.5)
        )

        plan = monitor_read.surface_plan(upside_down, ["votemper"], LEVELS)

        assert plan == [monitor_read.LEVEL, LEVELS - 1]
        assert rows_of(upside_down, ["votemper"], surface=plan) == rows_of(right_way, ["votemper"])

    def test_heights_that_start_at_the_surface(self, tmp_path):
        """As FVCOM's sigma layers: positive up, the first nearest 0"""
        path = write(tmp_path / "t.nc", {"votemper": ocean(land=False)}, positive="up", depths=(-0.1, -0.3, -0.6, -0.9))

        assert monitor_read.surface_plan(path, ["votemper"], LEVELS) == [monitor_read.LEVEL, 0]

    def test_an_axis_that_does_not_say_is_refused(self, tmp_path):
        path = write(tmp_path / "t.nc", {"votemper": ocean()}, positive=None)

        with pytest.raises(ValueError, match="positive"):
            monitor_read.surface_plan(path, ["votemper"], LEVELS)

    def test_the_top_value_where_the_top_level_is_missing_over_water(self, tmp_path):
        """Under an ice shelf: the first value of each column from the surface"""
        values = ocean()
        values[:, 0, 1, 1] = np.nan
        path = write(tmp_path / "t.nc", {"votemper": values})

        plan = monitor_read.surface_plan(path, ["votemper"], LEVELS)
        rows = rows_of(path, ["votemper"], surface=plan)

        assert plan == [monitor_read.TOP, monitor_read.FIRST]
        written = as_written(values)
        for row, step in zip(rows, written):
            top = step[0].copy()
            top[1, 1] = step[1, 1, 1]
            assert row["mean"] == pytest.approx(float(np.nanmean(top)))

    def test_the_top_value_from_the_last_level(self, tmp_path):
        values = ocean()
        values[:, 0, 1, 1] = np.nan
        right_way = write(tmp_path / "down.nc", {"votemper": values})
        upside_down = write(
            tmp_path / "up.nc", {"votemper": values[:, ::-1]}, positive="up", depths=(-6.0, -3.0, -1.5, -0.5)
        )

        plan = monitor_read.surface_plan(upside_down, ["votemper"], LEVELS)

        assert plan == [monitor_read.TOP, monitor_read.LAST]
        assert rows_of(upside_down, ["votemper"], surface=plan) == rows_of(
            right_way, ["votemper"], surface=[monitor_read.TOP, monitor_read.FIRST]
        )

    def test_a_variable_with_no_levels_has_no_plan(self, tmp_path):
        path = write(tmp_path / "t.nc", {"zos": ocean()[:, 0]})

        assert monitor_read.surface_plan(path, ["zos"], 1) is None


class TestOutputLikeGETMs:
    """The example simulation turned upside down, and written as GETM writes
    (tests/test_matchups.py's files, made the same way): the same numbers as
    the right way up"""

    @pytest.fixture(scope="class")
    def three_ways(self, tmp_path_factory):
        from test_matchups import _getm_like, _upside_down

        root = tmp_path_factory.mktemp("monitor_ways")
        source = sorted(glob.glob("data/example/2000/01/*grid_T.nc"))[0]
        with xr.open_dataset("data/example/e3t.nc", decode_times=False) as e3t:
            e3t = e3t.load()
        with xr.open_dataset(source, decode_times=False) as ds:
            ds = ds.load()
        _upside_down(ds).to_netcdf(root / "upside_down.nc")
        _getm_like(ds, e3t).to_netcdf(root / "getm.nc")
        return {"right_way": source, "upside_down": str(root / "upside_down.nc"), "getm": str(root / "getm.nc")}

    def numbers(self, path):
        with netCDF4.Dataset(path) as ds:
            levels = ds["votemper"].shape[1]
        plan = monitor_read.surface_plan(path, ["votemper"], levels)
        rows = rows_of(path, ["votemper"], levels=levels, surface=plan)
        return plan, [(row["time"], row["mean"], row["min"], row["max"], row["cells"]) for row in rows]

    def test_the_right_way_up_is_what_xarray_gives(self, three_ways):
        plan, found = self.numbers(three_ways["right_way"])
        with xr.open_dataset(three_ways["right_way"], decode_times=False) as ds:
            values = ds.votemper.values

        assert plan == [monitor_read.LEVEL, 0]
        for (_, mean, low, high, _), step in zip(found, values):
            assert mean == pytest.approx(float(np.nanmean(step[0].astype("f8"))))
            assert low == float(np.nanmin(step)) and high == float(np.nanmax(step))

    def test_upside_down_output_gives_the_same(self, three_ways):
        plan, found = self.numbers(three_ways["upside_down"])

        assert plan[1] in (monitor_read.LAST, 50)
        assert found == self.numbers(three_ways["right_way"])[1]

    def test_getm_like_output_gives_the_same(self, three_ways):
        """No coordinate variable on the vertical axis: the heights named in coordinates say which end is up"""
        plan, found = self.numbers(three_ways["getm"])

        assert plan[1] in (monitor_read.LAST, 50)
        assert found == self.numbers(three_ways["right_way"])[1]


# the days of 2012-01-01 since 1858-11-17, FVCOM's modified Julian day
MJD_2012 = 55927


def fvcom_like(path, temp, siglay=None, hours=None, fill=None, mesh=True):
    """A file laid out as raw FVCOM output: temp on (time, siglay, node), with
    the mesh's triangles (nv, unless not mesh) and FVCOM's times (a 32-bit
    time, Itime and Itime2), a time step an hour apart from 2012-01-01 if
    hours, else a day. siglay is (siglay, node), positive up, as FVCOM writes
    it; None leaves it out. fill is temp's _FillValue, if it has one."""
    steps, layers, nodes = temp.shape
    offsets = np.arange(steps) / 24.0 if hours else np.arange(steps, dtype="f8")
    with netCDF4.Dataset(path, "w") as ds:
        for name, size in (("node", nodes), ("nele", 1), ("three", 3), ("siglay", layers), ("time", None)):
            ds.createDimension(name, size)
        if mesh:
            ds.createVariable("nv", "i4", ("three", "nele"))[:] = [[1], [2], [3]]
        if siglay is not None:
            coordinate = ds.createVariable("siglay", "f4", ("siglay", "node"))
            coordinate.positive = "up"
            coordinate[:] = np.repeat(np.asarray(siglay, dtype="f4")[:, None], nodes, axis=1)
        time = ds.createVariable("time", "f4", ("time",))
        time.units = "days since 1858-11-17 00:00:00"
        time[:] = MJD_2012 + offsets
        itime = ds.createVariable("Itime", "i4", ("time",))
        itime.units = "days since 1858-11-17 00:00:00"
        itime[:] = MJD_2012 + np.floor(offsets)
        itime2 = ds.createVariable("Itime2", "i4", ("time",))
        itime2.units = "msec since 00:00:00"
        itime2[:] = np.round((offsets - np.floor(offsets)) * 86_400_000)
        variable = ds.createVariable("temp", "f4", ("time", "siglay", "node"), fill_value=fill)
        variable.set_auto_maskandscale(False)
        variable.units = "degrees_C"
        variable[:] = temp.astype("f4")
    return str(path)


@pytest.fixture(scope="module")
def fvcom(tmp_path_factory):
    """A file of raw FVCOM output, as tests/viewer_simulations.fvcom_file writes it"""
    from viewer_simulations import fvcom_file

    return fvcom_file(str(tmp_path_factory.mktemp("monitor_fvcom") / "estuary_0001.nc"), n_times=3)


class TestRawFVCOMOutput:
    """FVCOM's own layout (tests/viewer_simulations.fvcom_file): values on the
    nodes or elements of its mesh, sigma layers on a 2-D coordinate whose first
    is the surface, its times; and the same turned upside down"""

    def test_the_first_sigma_layer_is_the_surface(self, fvcom):
        assert monitor_read.surface_plan(fvcom, ["temp"], 5) == [monitor_read.LEVEL, 0]
        assert monitor_read.surface_plan(fvcom, ["u"], 5) == [monitor_read.LEVEL, 0]
        assert monitor_read.surface_plan(fvcom, ["zeta"], 1) is None

    @pytest.mark.parametrize("name, levels", [("temp", 5), ("u", 5), ("zeta", 1)])
    def test_the_nodes_and_elements_as_numpy_gives_them(self, fvcom, name, levels):
        """Every node or element counts the same in the surface mean"""
        with netCDF4.Dataset(fvcom) as ds:
            values = np.asarray(ds[name][:], dtype="f8")
        plan = monitor_read.surface_plan(fvcom, [name], levels)

        rows = rows_of(fvcom, [name], levels=levels, surface=plan)

        assert len(rows) == 3
        for row, step in zip(rows, values):
            assert row["mean"] == pytest.approx(float(np.mean(step[0] if levels > 1 else step)), rel=1e-12)
            assert (row["min"], row["max"]) == (float(step.min()), float(step.max()))
            assert (row["cells"], row["nonfinite"]) == (step.size, 0)
        assert [row["time"] for row in rows] == ["2012-01-01T00:00:00", "2012-01-02T00:00:00", "2012-01-03T00:00:00"]

    def test_upside_down_gives_the_same(self, tmp_path):
        """A sigma axis from the bottom (the layers and their coordinate both
        turned over) has its surface at the end"""
        temp = np.random.default_rng(3).normal(10.0, 2.0, (3, 4, 6))
        siglay = np.array([-0.125, -0.375, -0.625, -0.875])
        right_way = fvcom_like(tmp_path / "right.nc", temp, siglay)
        upside_down = fvcom_like(tmp_path / "up.nc", temp[:, ::-1], siglay[::-1])

        plan = monitor_read.surface_plan(upside_down, ["temp"], 4)

        assert monitor_read.surface_plan(right_way, ["temp"], 4) == [monitor_read.LEVEL, 0]
        assert plan == [monitor_read.LEVEL, 3]
        found = rows_of(upside_down, ["temp"], levels=4, surface=plan)
        assert found == rows_of(right_way, ["temp"], levels=4)
        assert found[1]["mean"] == pytest.approx(float(np.mean(temp[1, 0].astype("f4").astype("f8"))), rel=1e-12)

    def test_with_no_sigma_coordinate_its_first_layer_is_the_surface(self, tmp_path):
        """As FVCOM writes them; a file not on a mesh that says nothing is still refused"""
        path = fvcom_like(tmp_path / "t.nc", np.ones((2, 3, 4)))

        assert monitor_read.surface_plan(path, ["temp"], 3) == [monitor_read.LEVEL, 0]

    def test_times_more_often_than_daily_are_read_exactly(self, tmp_path):
        """FVCOM's 32-bit time is minutes out; its Itime and Itime2 are not"""
        path = fvcom_like(tmp_path / "t.nc", np.ones((3, 2, 4)), [-0.25, -0.75], hours=True)
        import cftime

        out = cftime.num2date(float(np.float32(MJD_2012 + 1 / 24)), "days since 1858-11-17 00:00:00")

        rows = rows_of(path, ["temp"], levels=2)

        assert [row["time"] for row in rows] == ["2012-01-01T00:00:00", "2012-01-01T01:00:00", "2012-01-01T02:00:00"]
        assert (out.hour, out.minute) != (1, 0)


def dried(fill=-2e20):
    """temp on (time, layer, node), with nodes 1 and 2 dry for 4% of the second
    mean and node 3 for 6.6% of the third, as FVCOM-ERSEM averages its fill
    into them (aqua_v16's 3 m nodes), whole columns; and where those are."""
    temp = np.random.default_rng(5).normal(10.0, 2.0, (3, 4, 6))
    dry = np.zeros(temp.shape, dtype=bool)
    dry[1, :, 1:3] = True
    dry[2, :, 3] = True
    temp[1, :, 1:3] = fill * 0.04 + 0.96 * temp[1, :, 1:3]
    temp[2, :, 3] = fill * 0.066 + 0.934 * temp[2, :, 3]
    return temp, dry


class TestFVCOMDryingNodes:
    """A node dry for part of a mean has FVCOM's fill value averaged into it:
    left out as missing in raw FVCOM output (the user's choice, 2026-12-14)"""

    SIGLAY = [-0.125, -0.375, -0.625, -0.875]

    def test_a_mean_with_the_fill_averaged_into_it_is_left_out(self, tmp_path):
        temp, dry = dried()
        path = fvcom_like(tmp_path / "t.nc", temp, self.SIGLAY, fill=-2e20)

        plan = monitor_read.surface_plan(path, ["temp"], 4)
        rows = rows_of(path, ["temp"], levels=4, surface=plan)

        assert plan == [monitor_read.LEVEL, 0]
        written = np.where(dry, np.nan, temp.astype("f4").astype("f8"))
        for row, step in zip(rows, written):
            assert row["mean"] == pytest.approx(float(np.nanmean(step[0])), rel=1e-12)
            assert (row["min"], row["max"]) == (float(np.nanmin(step)), float(np.nanmax(step)))
            assert (row["cells"], row["nonfinite"]) == (int(np.count_nonzero(~np.isnan(step))), 0)
        assert [row["cells"] for row in rows] == [24, 16, 20]

    def test_only_in_raw_fvcom_output(self, tmp_path):
        """The same file without FVCOM's mesh: the means are values, or too large to be"""
        temp, _ = dried()
        path = fvcom_like(tmp_path / "t.nc", temp, self.SIGLAY, fill=-2e20, mesh=False)

        rows = rows_of(path, ["temp"], levels=4)

        assert rows[1]["min"] == float(np.float32(temp[1, :, 1:3].min()))
        # 6.6% of -2e20 is more than HUGE: not finite, not missing
        assert (rows[2]["cells"], rows[2]["nonfinite"]) == (24, 4)

    def test_a_fill_of_a_size_a_value_can_have_is_not_shared(self, tmp_path):
        """-999 averaged into a mean cannot be told from a value"""
        temp, _ = dried(fill=-999.0)
        path = fvcom_like(tmp_path / "t.nc", temp, self.SIGLAY, fill=-999.0)

        rows = rows_of(path, ["temp"], levels=4)

        assert [row["cells"] for row in rows] == [24, 24, 24]
        assert rows[1]["min"] == float(np.float32(temp[1, :, 1:3].min()))

    def test_in_a_sum(self, tmp_path):
        """A cell dry in a part of a sum is missing in the sum"""
        temp, dry = dried()
        path = fvcom_like(tmp_path / "t.nc", temp, self.SIGLAY, fill=-2e20)

        rows = rows_of(path, ["temp"], tree=model_expr.tree("temp+temp"), levels=4)

        assert [row["cells"] for row in rows] == [24, 16, 20]
        assert rows[1]["min"] == pytest.approx(2 * float(np.nanmin(np.where(dry, np.nan, temp.astype("f4"))[1])))


class TestOnlyATimeStepIsEverHeld:
    def test_the_values_are_read_a_time_step_at_a_time(self, tmp_path, monkeypatch):
        path = write(tmp_path / "t.nc", {"votemper": ocean(), "vosaline": ocean(3)})
        read = []
        step = monitor_read._H5Variable.step

        def one_step(self, index, out=None):
            values = step(self, index, out)
            read.append((os.path.basename(self.dataset.name), index, values.shape))
            return values

        def whole(self):
            assert self.dataset.ndim == 1, f"all of {self.dataset.name} was read"
            return self.dataset[()]

        monkeypatch.setattr(monitor_read._H5Variable, "step", one_step)
        monkeypatch.setattr(monitor_read._H5Variable, "values", whole)

        monitor_read.read(path, [spec(["votemper"], key="t"), spec(["vosaline"], key="s")])

        assert read == [(name, index, (LEVELS, ROWS, COLUMNS)) for name in ("votemper", "vosaline") for index in range(STEPS)]

    @pytest.mark.parametrize("cells", [1, 7, ROWS * COLUMNS, 2 * ROWS * COLUMNS + 1])
    def test_a_step_gone_through_a_slab_at_a_time_gives_the_same_numbers(self, tmp_path, monkeypatch, cells):
        """What is worked out of a time step is made a few levels (or rows) at a
        time: the numbers are those of the step taken whole"""
        values = ocean()
        values[:, 0, 1, 1] = np.nan
        values[1, 2, 3, 1] = np.inf
        path = write(tmp_path / "down.nc", {"votemper": values, "a": ocean(1), "b": ocean(2), "zos": ocean(4)[:, 0]})
        up = write(tmp_path / "up.nc", {"votemper": values[:, ::-1]}, positive="up", depths=(-6.0, -3.0, -1.5, -0.5))
        asked = [
            (path, spec(["votemper"], key="first level")),
            (path, spec(["votemper"], surface=(monitor_read.LEVEL, 2), key="a level inside")),
            (path, spec(["votemper"], surface=(monitor_read.TOP, monitor_read.FIRST), key="top value")),
            (up, spec(["votemper"], surface=(monitor_read.TOP, monitor_read.LAST), key="top value, upside down")),
            (path, spec(["votemper"], levels=1, surface=None, key="every cell")),
            (path, spec(["zos"], levels=1, surface=None, key="no levels")),
            (path, spec(["a", "b"], tree=model_expr.tree("a+b"), key="sum")),
            (path, spec(["a", "b"], tree=model_expr.tree("2*a-b/4"), surface=(monitor_read.TOP, monitor_read.FIRST), key="formula")),
        ]

        def read():
            return {one["key"]: monitor_read.read(file, [one])[one["key"]]["rows"] for file, one in asked}

        whole = read()
        monkeypatch.setattr(monitor_read, "SLAB_CELLS", cells)
        in_slabs = read()

        assert len(monitor_read._slabs((LEVELS, ROWS, COLUMNS))) == max(1, -(-LEVELS // max(1, cells // (ROWS * COLUMNS))))
        for key, rows in whole.items():
            for row, other in zip(rows, in_slabs[key], strict=True):
                assert other["mean"] == pytest.approx(row["mean"], rel=1e-12), key
                assert {**other, "mean": None} == {**row, "mean": None}, key
        # and the upside-down file's top values are the right-way-up file's
        for row, other in zip(in_slabs["top value"], in_slabs["top value, upside down"], strict=True):
            assert other["mean"] == pytest.approx(row["mean"], rel=1e-12)

    def test_a_sum_does_not_keep_its_time_steps(self, tmp_path, monkeypatch):
        """A sum read over many time steps needs the memory of one of them (a
        worker reading a month of daily output once held every day's parts as
        64-bit numbers, gigabytes of them, until the garbage collector ran)"""
        import gc
        import tracemalloc

        steps, shape = 40, (4, 100, 100)
        path = str(tmp_path / "many.nc")
        rng = np.random.default_rng(5)
        with netCDF4.Dataset(path, "w") as ds:
            ds.createDimension("time_counter", None)
            for name, size in zip(("deptht", "y", "x"), shape):
                ds.createDimension(name, size)
            time = ds.createVariable("time_counter", "f8", ("time_counter",))
            time.units = "days since 2000-01-01 00:00:00"
            time[:] = np.arange(steps) + 0.5
            depth = ds.createVariable("deptht", "f4", ("deptht",))
            depth.positive = "down"
            depth[:] = np.arange(shape[0]) + 0.5
            for name in ("a", "b"):
                variable = ds.createVariable(name, "f4", ("time_counter", "deptht", "y", "x"), fill_value=1e20)
                variable[:] = rng.normal(10.0, 3.0, (steps,) + shape).astype("f4")
        asked = [spec(["a", "b"], tree=model_expr.tree("a+b"), levels=shape[0])]
        monkeypatch.setattr(monitor_read, "SLAB_CELLS", shape[1] * shape[2])
        # what is imported, and kept by the libraries, the first time is not counted
        assert len(monitor_read.read(path, asked)["it"]["rows"]) == steps
        step_bytes = int(np.prod(shape)) * 4
        every_step = steps * 2 * step_bytes * 2  # each part of each step as 64-bit numbers

        gc.collect()
        gc.disable()
        tracemalloc.start()
        try:
            rows = monitor_read.read(path, asked)["it"]["rows"]
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
            gc.enable()

        assert len(rows) == steps
        assert peak < 12 * step_bytes, f"{peak / step_bytes:.1f} time steps held"
        assert peak < every_step / 10

    def test_the_size_of_a_time_step(self, tmp_path):
        path = write(tmp_path / "t.nc", {"votemper": ocean(), "zos": ocean()[:, 0]})

        assert monitor_read.step_bytes(path, ["zos", "votemper"]) == LEVELS * ROWS * COLUMNS * 4


@pytest.mark.parametrize("fmt", ["NETCDF4", "NETCDF3_CLASSIC"])
def test_months_since_a_date_are_read_as_the_viewer_reads_them(tmp_path, fmt):
    """The World Ocean Atlas dates its climatology in months, which cftime refuses."""
    path = str(tmp_path / "woa.nc")
    with netCDF4.Dataset(path, "w", format=fmt) as out:
        for name, size in (("time", 2), ("lat", 2), ("lon", 2)):
            out.createDimension(name, size)
        time = out.createVariable("time", "f4", ("time",))
        time.units = "months since 1965-01-01 00:00:00"
        time[:] = [0.5, 13]
        out.createVariable("n_an", "f4", ("time", "lat", "lon"))[:] = np.ones((2, 2, 2))
    source = monitor_read.open_file(path)
    try:
        times = monitor_read.times_of(source, source.variable("n_an"))
    finally:
        source.close()
    assert times == ["1965-01-16T12:00:00", "1966-02-01T00:00:00"]
