"""The plots of a location of NEMO output are at the real depths of its cells (oceanval.viewer_nemo): the middle of each, by
the thickness of those above it and its own, wherever that is. The depths expected are worked out with xarray and numpy from
the files, as a user would."""

import os
import threading

import numpy as np
import pytest
import xarray as xr
from viewer_simulations import CELLS, fvcom_simulation, levels_file, nemo_cells, nemo_column

from oceanval import nemo, viewer_catalogue, viewer_nemo, viewer_point

CELL = {"y": 3, "x": 5}
DAYS = np.arange(6) + 0.5


def middles(thickness):
    """The depth of the middle of each cell of columns of thicknesses, along their last dimension."""
    return np.cumsum(thickness, axis=-1) - thickness / 2


def written(path, name="e3t", cell=CELL):
    """The thickness of a column in a file: (times, levels)."""
    with xr.open_dataset(path, decode_times=False) as ds:
        found = ds[name].isel(cell).values
    return found if found.ndim == 2 else found[None]


class Plots:
    """The plots of a cell of a simulation, read to the end."""

    def __init__(self, folder, name="temp", cell=CELL, ndown=0, stream=None, wait=True):
        self.catalogue = viewer_catalogue.scan(str(folder), ndown, wait=wait)
        streams = [each["id"] for each in self.catalogue.streams if name in each["variables"]]
        self.stream = streams[0] if stream is None else stream
        self.name = name
        self.points = viewer_point.Points()
        self.data = self.points.data(self.catalogue, self.stream, [name], cell, ())

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.points.close()
        self.catalogue.close()

    def state(self, kind, step=0, level=0, first=None, last=None):
        want = viewer_point.Want(kind, self.data.shown(step), level, first, last)
        for _ in range(400):
            state, complete, error = self.points.follow("page", self.data, want)
            assert not error
            if complete:
                return state
        raise AssertionError("It was never read.")

    def depths(self, kind, **asked):
        """(the depths of the plot's levels, its values)."""
        state = self.state(kind, **asked)
        about = state.about or self.data.about
        return np.array(about["level_values"])[state.levels], state.values

    def words(self):
        return viewer_nemo.words(self.catalogue, self.stream, self.name)


@pytest.fixture
def same_file(tmp_path):
    """Two files of three days each, with e3t."""
    for number in range(2):
        days = DAYS[3 * number:3 * number + 3]
        nemo_cells(tmp_path / f"a_1d_2000010{number + 1}_grid_T.nc", {"temp": "tzyx", "ssh": "tyx"}, days, "moves")
    return tmp_path


def thickness_of(folder, pattern="grid_T"):
    paths = sorted(str(path) for path in folder.iterdir() if pattern in path.name)
    return np.concatenate([written(path) for path in paths])


class TestTheThicknessIsInTheSameFile:
    def test_a_profile_is_at_the_middle_of_the_cells_at_its_time(self, same_file):
        expected = middles(thickness_of(same_file))
        # (the depths are of a sea surface that goes up and down, and nowhere near the nominal ones)
        assert np.ptp(expected[:, -1]) > 1 and expected.max() < 300
        with Plots(same_file) as plots:
            for step in (0, 4, 2):
                depths, values = plots.depths("profile", step=step)
                np.testing.assert_allclose(depths, expected[step], rtol=1e-5)
                np.testing.assert_allclose(values[0], 100 * (step % 3) + 10 * np.arange(6) + 3.5, rtol=1e-5)
            assert plots.data.notes() == [] and plots.words() == "e3t"

    @pytest.mark.parametrize("kind", ["meanprofile", "section"])
    def test_plots_of_every_time_are_at_the_average_over_them(self, same_file, kind):
        expected = middles(thickness_of(same_file))
        with Plots(same_file) as plots:
            depths, values = plots.depths(kind)
            np.testing.assert_allclose(depths, expected.mean(axis=0), rtol=1e-5)
            assert values.shape == (6, 6) and np.isfinite(values).all()
            # and over the years chosen, if some are
            depths, _ = plots.depths(kind, first=2, last=3)
            np.testing.assert_allclose(depths, expected[2:4].mean(axis=0), rtol=1e-5)

    def test_the_depths_of_a_time_series_are_named(self, same_file):
        expected = middles(thickness_of(same_file)).mean(axis=0)
        with Plots(same_file) as plots:
            state = plots.state("series", level=5)
            named = [float(text.split()[0]) for text in state.about["level_texts"]]
            # (an average of a few times)
            np.testing.assert_allclose(named, expected, atol=0.01 * expected[-1])
            assert state.levels == [5]

    def test_a_time_series_read_first_leaves_nothing_out(self, same_file):
        """The values of every depth can be in one block, and so be read by a time series, without the thickness."""
        expected = middles(thickness_of(same_file))
        for path in same_file.iterdir():
            with xr.open_dataset(path, decode_times=False) as ds:
                ds = ds.load()
            ds.to_netcdf(path, encoding={"temp": {"zlib": True, "chunksizes": (3, *CELLS)}})
        with Plots(same_file) as plots:
            plots.state("series")
            assert set(plots.data._values) == set(range(6))
            depths, _ = plots.depths("meanprofile")
            np.testing.assert_allclose(depths, expected.mean(axis=0), rtol=1e-5)

    def test_a_plot_made_before_the_last_thickness_came_is_not_the_last(self, same_file, monkeypatch):
        """The thickness of a day can come after the plot is worked out, and before it is said to be all there."""
        expected = middles(thickness_of(same_file))
        for path in same_file.iterdir():
            with xr.open_dataset(path, decode_times=False) as ds:
                ds = ds.load()
            ds.to_netcdf(path, encoding={"temp": {"zlib": True, "chunksizes": (3, *CELLS)}})
        with Plots(same_file) as plots:
            plots.state("series")
            want = viewer_point.Want("meanprofile", plots.data.shown(0), 0)

            def state(asked, real=plots.data.state):
                made = real(asked)
                job = plots.points._jobs.get("page")
                if job is not None and threading.current_thread() is not job.thread and job.covers(plots.data, asked):
                    job.thread.join(30)
                return made

            monkeypatch.setattr(plots.data, "state", state)
            for _ in range(20):
                made, complete, _ = plots.points.follow("page", plots.data, want, wait=False)
                if complete:
                    break
            assert complete
            depths = np.array((made.about or plots.data.about)["level_values"])[made.levels]
            np.testing.assert_allclose(depths, expected.mean(axis=0), rtol=1e-5)

    def test_nothing_of_it_is_read_on_the_click(self, same_file):
        with Plots(same_file) as plots:
            want = viewer_point.Want("series", plots.data.shown(0), 0)
            assert plots.data.look(want).here and "profile" in plots.data.plots(want)
            assert not plots.data.cells.partner._values and plots.data.cells.column is None
            assert "beside" not in plots.data.spec

    def test_the_top_cells_are_read_with_the_values(self, same_file, monkeypatch):
        """In the same opening of the files: nothing of the thickness is left to be read after them."""
        read = []
        monkeypatch.setattr(viewer_point.Job, "_read", lambda job, data, state, spec, real=viewer_point.Job._read: (
            read.append((data is job.data, spec.get("beside"))), real(job, data, state, spec))[1])
        with Plots(same_file) as plots:
            plots.depths("section")
        assert read == [(True, {"name": "e3t", "axes": ["t", 0, 3, 5]})]

    def test_a_variable_with_no_depths_is_left_alone(self, same_file):
        with Plots(same_file, name="ssh") as plots:
            assert plots.data.cells is None and plots.words() is None and plots.data.notes() == []
            assert plots.state("series").values[:, 0].size == 6

    def test_the_page_is_told(self, same_file):
        with Plots(same_file) as plots:
            summary = plots.catalogue.summary()
        assert summary["streams"][0]["nemo"] is True
        assert summary["variables"]["temp"]["streams"][0]["thickness"] == "e3t"
        assert summary["variables"]["ssh"]["streams"][0]["thickness"] is None


@pytest.mark.parametrize("name, described", [
    ("thkcello", {"long_name": "Ocean Model Cell Thickness", "units": "m"}), ("thickcello", {"units": "m"}),
    ("vovvle3t", {"long_name": "Level thickness", "units": "m"}), ("depth", {"long_name": "T-cell thickness", "units": "m"}),
])
def test_it_is_found_by_other_names(tmp_path, name, described):
    path = nemo_cells(tmp_path / "a_grid_T.nc", {"temp": "tzyx"}, DAYS, "moves", name=name, described=described)
    with Plots(tmp_path) as plots:
        assert plots.words() == name
        np.testing.assert_allclose(plots.depths("profile", step=1)[0], middles(written(path, name))[1], rtol=1e-5)


class TestTheThicknessIsInAnotherFileType:
    def test_written_as_often(self, tmp_path):
        for number in range(2):
            days = DAYS[3 * number:3 * number + 3]
            nemo_cells(tmp_path / f"a_1d_2000010{number + 1}_grid_T.nc", {"votemper": "tzyx"}, days, "moves")
            nemo_cells(tmp_path / f"a_1d_2000010{number + 1}_ptrc_T.nc", {"chl": "tzyx"}, days)
        expected = middles(thickness_of(tmp_path))
        with Plots(tmp_path, name="chl") as plots:
            assert plots.words() == "e3t, in a_1d_20000101_grid_T.nc"
            np.testing.assert_allclose(plots.depths("profile", step=4)[0], expected[4], rtol=1e-5)
            np.testing.assert_allclose(plots.depths("section")[0], expected.mean(axis=0), rtol=1e-5)
            assert plots.data.notes() == []

    def test_written_less_often_is_that_of_the_nearest_time(self, tmp_path):
        nemo_cells(tmp_path / "a_1d_ptrc_T.nc", {"chl": "tzyx"}, np.arange(12) + 0.5)
        coarse = np.array([1.5, 5.5, 9.5])
        path = nemo_cells(tmp_path / "a_4d_grid_T.nc", {"votemper": "tzyx"}, coarse, "moves")
        expected = middles(written(path))
        with Plots(tmp_path, name="chl") as plots:
            np.testing.assert_allclose(plots.depths("profile", step=6)[0], expected[1], rtol=1e-5)
            np.testing.assert_allclose(plots.depths("profile", step=11)[0], expected[2], rtol=1e-5)
            nearest = [np.abs(coarse - day).argmin() for day in np.arange(12) + 0.5]
            np.testing.assert_allclose(plots.depths("meanprofile")[0], expected[nearest].mean(axis=0), rtol=1e-5)
            assert plots.data.notes() == []

    def test_of_other_years_is_said(self, tmp_path):
        nemo_cells(tmp_path / "a_1d_ptrc_T.nc", {"chl": "tzyx"}, np.arange(6) + 0.5)
        nemo_cells(tmp_path / "b_1d_grid_T.nc", {"votemper": "tzyx"}, np.arange(6) + 900.5, "moves")
        with Plots(tmp_path, name="chl") as plots:
            plots.depths("profile")
            assert plots.data.notes() == [
                "The depths are from the thickness of the cells at another time (e3t in b_1d_grid_T.nc)."
            ]

    def test_while_the_times_are_still_being_read(self, tmp_path):
        """Files written as often are taken to be in the same order until their times say so."""
        for number in range(3):
            days = DAYS[2 * number:2 * number + 2]
            nemo_cells(tmp_path / f"a_1d_2000010{number + 1}_grid_T.nc", {"votemper": "tzyx"}, days, "moves")
            nemo_cells(tmp_path / f"a_1d_2000010{number + 1}_ptrc_T.nc", {"chl": "tzyx"}, days)
        expected = middles(thickness_of(tmp_path))
        with Plots(tmp_path, name="chl", wait=False) as plots:
            assert plots.data.pending()
            np.testing.assert_allclose(plots.depths("section")[0], expected.mean(axis=0), rtol=1e-5)

    def test_another_grid_is_not_taken(self, tmp_path):
        nemo_cells(tmp_path / "a_1d_ptrc_T.nc", {"chl": "tzyx"}, DAYS)
        nemo_cells(tmp_path / "b_1d_grid_T.nc", {"votemper": "tzyx"}, DAYS, "moves", place=20.0)
        with Plots(tmp_path, name="chl") as plots:
            depths, _ = plots.depths("profile")
            assert depths[-1] == 4000.0
            assert plots.data.notes() == [
                "The depths are the model's nominal ones, as the thickness of the cells (e3t in b_1d_grid_T.nc) is of another grid."
            ]


class TestTheThicknessIsInAFileBesideTheOutput:
    @pytest.fixture
    def output(self, tmp_path):
        """A simulation with its files a directory down."""
        (tmp_path / "2000").mkdir()
        nemo_cells(tmp_path / "2000" / "a_1d_ptrc_T.nc", {"chl": "tzyx"}, DAYS, steps="z")
        return tmp_path

    @pytest.mark.parametrize("kind", ["rest", "steps"])
    def test_a_mesh_file(self, output, kind):
        nemo_cells(output / "mesh_mask.nc", {}, DAYS, kind, steps="z")
        rest = nemo_column(DAYS, "z")[1][:, 3, 5]
        wet = np.isfinite(rest)
        assert 0 < wet.sum() < 6
        with Plots(output, name="chl", ndown=1) as plots:
            called = "e3t_0" if kind == "rest" else "e3t_1d"
            assert plots.words() == f"{called}, in mesh_mask.nc"
            for asked in ("profile", "meanprofile"):
                depths, values = plots.depths(asked)
                np.testing.assert_allclose(depths, middles(rest[wet]), rtol=1e-5)
                assert np.isfinite(values).all()
            assert plots.data.notes() == [
                f"The depths are those of the water at rest, from the thickness of the cells ({called} in mesh_mask.nc)."
            ]

    def test_one_time_of_e3t(self, output):
        """As in the example simulation: e3t.nc in the simulation's folder."""
        path = nemo_cells(output / "e3t.nc", {"other": "tyx"}, DAYS[2:3], "moves", steps="z")
        expected = written(path)[0]
        with Plots(output, name="chl", ndown=1) as plots:
            depths, _ = plots.depths("meanprofile")
            np.testing.assert_allclose(depths, middles(expected[np.isfinite(expected)]), rtol=1e-5)
            assert "at another time (e3t in e3t.nc)" in plots.data.notes()[0]

    def test_it_is_not_looked_for_if_the_output_has_it(self, tmp_path, monkeypatch):
        nemo_cells(tmp_path / "a_grid_T.nc", {"temp": "tzyx"}, DAYS, "moves")
        monkeypatch.setattr(nemo, "files_beside", lambda *_, **__: pytest.fail("It was looked for."))
        with Plots(tmp_path) as plots:
            assert plots.catalogue.beside is None

    def test_there_is_none(self, output):
        with Plots(output, name="chl", ndown=1) as plots:
            assert plots.words() == ""
            depths, _ = plots.depths("profile")
            assert depths[1] == 500.0
            assert plots.data.notes() == [viewer_nemo.NOT_FOUND]


class TestCells:
    def test_the_thickness_is_not_masked_below_the_sea_bed(self, tmp_path):
        """NEMO writes that of the water at rest there, which has nothing to do with the column above."""
        _, rest, moving = nemo_column(DAYS, "z")
        thickness = np.where(np.isfinite(moving), moving, 77.0)
        nemo_cells(tmp_path / "a_grid_T.nc", {"temp": "tzyx"}, DAYS, thickness, steps="z")
        wet = np.isfinite(rest[:, 3, 5])
        with Plots(tmp_path) as plots:
            depths, _ = plots.depths("profile", step=2)
            np.testing.assert_allclose(depths, middles(moving[2, wet, 3, 5]), rtol=1e-5)

    def test_values_below_the_sea_bed_are_left_out(self, tmp_path):
        """Zeros that the file does not say are missing, where there is no cell."""
        path = nemo_cells(tmp_path / "a_grid_T.nc", {"temp": "tzyx"}, DAYS, "moves", steps="z")
        with xr.open_dataset(path, decode_times=False) as ds:
            ds = ds.load()
        ds["temp"] = ds["temp"].fillna(0.0)
        ds.to_netcdf(path)
        cells = np.isfinite(written(path)[0]).sum()
        with Plots(tmp_path) as plots:
            depths, _ = plots.depths("profile")
            assert len(depths) == cells < 6

    def test_no_thickness_at_the_top(self, tmp_path):
        """Under an ice shelf: how deep the top of the water is, the thickness does not say."""
        thickness = nemo_column(DAYS)[2]
        thickness[:, :2] = np.nan
        nemo_cells(tmp_path / "a_grid_T.nc", {"temp": "tzyx"}, DAYS, thickness)
        with Plots(tmp_path) as plots:
            assert plots.depths("profile")[0][0] == 2.0
            assert "nominal ones, as the thickness of the cells (e3t) has none there" in plots.data.notes()[0]

    def test_cells_that_do_not_stretch_alike(self, tmp_path):
        """z-tilde: each time's own column is read, and an average is of a few of them."""
        thickness = nemo_column(DAYS)[2]
        thickness = thickness * (1 + 0.2 * np.sin(np.arange(6))[None, :, None, None] * np.cos(DAYS)[:, None, None, None])
        expected = middles(thickness[:, :, 3, 5])
        nemo_cells(tmp_path / "a_grid_T.nc", {"temp": "tzyx"}, DAYS, thickness)
        with Plots(tmp_path) as plots:
            for step in (0, 3):
                np.testing.assert_allclose(plots.depths("profile", step=step)[0], expected[step], rtol=1e-5)
            assert not plots.data.cells.elastic
            np.testing.assert_allclose(plots.depths("meanprofile")[0], expected.mean(axis=0), rtol=0.05)

    def test_levels_written_bottom_first(self, tmp_path):
        path = nemo_cells(tmp_path / "a_grid_T.nc", {"temp": "tzyx"}, DAYS, "moves")
        with xr.open_dataset(path, decode_times=False) as ds:
            ds = ds.load().isel(deptht=slice(None, None, -1))
        ds.to_netcdf(path)
        expected = middles(written(path)[:, ::-1])[1][::-1]
        with Plots(tmp_path) as plots:
            depths, values = plots.depths("profile", step=1)
            np.testing.assert_allclose(depths, expected, rtol=1e-5)
            assert depths[0] > depths[-1] and values[0][0] > values[0][-1]

    def test_the_edges_of_the_cells(self, tmp_path):
        """A vertical velocity is on them: the top one is the sea surface."""
        path = nemo_cells(tmp_path / "a_grid_T.nc", {"temp": "tzyx"}, DAYS, "moves")
        nemo_cells(tmp_path / "a_grid_W.nc", {"wo": "tzyx"}, DAYS, vertical="depthw")
        thickness = written(path)[1]
        with Plots(tmp_path, name="wo") as plots:
            depths, _ = plots.depths("profile", step=1)
            np.testing.assert_allclose(depths, np.cumsum(thickness) - thickness, atol=1e-3)
            assert plots.data.notes() == []

    @pytest.mark.parametrize("own", [True, False])
    def test_a_velocity_is_at_its_own_cells(self, tmp_path, own):
        nemo_cells(tmp_path / "a_grid_T.nc", {"temp": "tzyx"}, DAYS, "moves")
        path = nemo_cells(
            tmp_path / "a_grid_U.nc", {"uo": "tzyx"}, DAYS, "moves" if own else None, name="e3u", described={"units": "m"},
            vertical="depthu", place=0.25,
        )
        expected = middles(written(path, "e3u") if own else thickness_of(tmp_path))[2]
        with Plots(tmp_path, name="uo") as plots:
            np.testing.assert_allclose(plots.depths("profile", step=2)[0], expected, rtol=1e-5)
            notes = plots.data.notes()
        assert notes == ([] if own else ["The depths are those of the T cell beside it (e3t in a_grid_T.nc)."])

    def test_files_of_one_time_with_no_dimension_of_times(self, tmp_path):
        for number, day in enumerate(DAYS[:3]):
            nemo_cells(tmp_path / f"a_1d_2000010{number + 1}_grid_T.nc", {"temp": "tzyx"}, [day], "moves", time=False)
        expected = middles(thickness_of(tmp_path))
        with Plots(tmp_path) as plots:
            np.testing.assert_allclose(plots.depths("profile", step=2)[0], expected[2], rtol=1e-5)
            np.testing.assert_allclose(plots.depths("meanprofile")[0], expected.mean(axis=0), rtol=1e-5)

    def test_a_file_that_cannot_be_read(self, same_file):
        with Plots(same_file) as plots:
            path = plots.catalogue.streams[0]["files"][1]
            os.truncate(path, 100)
            depths, values = plots.depths("meanprofile")
            np.testing.assert_allclose(depths, middles(written(plots.catalogue.streams[0]["files"][0])).mean(axis=0), rtol=1e-5)
            assert np.isnan(values[3:]).all()


class TestOtherModels:
    def test_they_have_no_cells_of_nemos(self, tmp_path):
        fvcom_simulation(str(tmp_path / "fvcom"))
        (tmp_path / "getm").mkdir()
        levels_file(str(tmp_path / "getm" / "a.nc"), height="up")
        for folder in ("fvcom", "getm"):
            # (GETM's are where its heights say they are, see test_viewer_levels)
            with Plots(tmp_path / folder, cell={"node": 40} if folder == "fvcom" else {"y": 6, "x": 5}) as plots:
                assert not plots.catalogue.nemo and plots.data.cells is None and plots.words() is None
                assert plots.data.notes() == []
                assert plots.state("profile").about is not None

    def test_fvcoms_layers_are_where_they_were(self, tmp_path):
        """siglay (h + zeta), h being 20 + 200 (lon + 5) and zeta 0.5."""
        from viewer_simulations import fvcom_mesh

        output = fvcom_simulation(str(tmp_path / "fvcom"))
        water = 20.5 + 200 * (fvcom_mesh()[0][40] + 5)
        with Plots(output, cell={"node": 40}) as plots:
            for kind in ("profile", "section"):
                np.testing.assert_allclose(plots.depths(kind)[0], (np.arange(5) + 0.5) / 5 * water, rtol=1e-5)


def test_the_grid_of_the_tests():
    assert CELLS == nemo_column(DAYS)[1].shape
