"""Variables that a file's header has but CDO cannot read (cdo_check.unreadable): the reason is given, and the command
suggested puts it right, in matchup, Analyze, its file check and the compatibility check."""

import os
import re
import subprocess

import netCDF4
import numpy as np
import pandas as pd
import pytest

import oceanval
from oceanval import analysis, cdo_check, compat_check, extent, model_check
from oceanval.app import App
from test_app import leftover_dir, post  # noqa: F401 (leftover_dir is autouse)
from test_grid_approval import to_analyze_files
from test_grid_beside import afresh  # noqa: F401 (autouse)

LON, LAT = np.arange(-5.0, 3.0), np.arange(50.0, 56.0)
SIZES = {"record": 1, "exp": 1, "run": 2, "time": 12, "depth": 1, "lat": len(LAT), "lon": len(LON),
         "tile": 3, "j": 4, "i": 4, "node": 7, "face": 9, "layer": 1, "member": 3}


def write(path, dims, name="thetao", text=(), others=None):
    """A file of name on dims (and of others, {name: dims}), with coordinates; those in text are of text."""
    os.makedirs(os.path.dirname(str(path)) or ".", exist_ok=True)
    with netCDF4.Dataset(path, "w") as ds:
        every = {name: dims, **(others or {})}
        for dim in dict.fromkeys(dim for each in every.values() for dim in each):
            ds.createDimension(dim, SIZES[dim])
            if dim in text:
                ds.createVariable(dim, str, (dim,))[:] = np.array([f"{dim}{k}" for k in range(SIZES[dim])], dtype=object)
        for dim, values, about in (
            ("time", np.arange(12) * 30.4 + 15, {"units": "days since 2000-01-01", "standard_name": "time", "axis": "T"}),
            ("depth", [5.0], {"units": "m", "positive": "down", "axis": "Z"}),
            ("lat", LAT, {"units": "degrees_north", "standard_name": "latitude"}),
            ("lon", LON, {"units": "degrees_east", "standard_name": "longitude"}),
        ):
            if dim in ds.dimensions:
                ds.createVariable(dim, "f8", (dim,))[:] = values
                ds[dim].setncatts(about)
        if "tile" in ds.dimensions:
            for key, unit in (("XC", "degrees_east"), ("YC", "degrees_north")):
                ds.createVariable(key, "f8", ("tile", "j", "i"))[:] = np.arange(48).reshape(3, 4, 4)
                ds[key].units = unit
        for key, on in every.items():
            variable = ds.createVariable(key, "f4", on, fill_value=1e20)
            variable.setncatts({"units": "degC", "long_name": key})
            if "tile" in on:
                variable.coordinates = "YC XC"
            shape = [SIZES[dim] for dim in on]
            variable[:] = np.arange(np.prod(shape)).reshape(shape)
    return str(path)


# {layout: (dimensions, coordinates of text, the reason, the command)}
MENDED = {
    "an extra one of five": (("record", "time", "depth", "lat", "lon"), (),
                             "it has 5 dimensions (record, time, depth, lat, lon), and CDO reads at most 4",
                             "ncwa -a record in.nc out.nc"),
    "an extra one of text": (("exp", "time", "lat", "lon"), ("exp",),
                             "its dimensions are (exp, time, lat, lon), and CDO needs time to be the first",
                             "ncks -C -x -v exp in.nc no_text.nc && ncwa -a exp no_text.nc out.nc"),
    "time last": (("node", "time"), (), "its dimensions are (node, time), and CDO needs time to be the first",
                  "ncpdq -a time,node in.nc out.nc"),
    "depth before time": (("depth", "time", "lat", "lon"), (),
                          "its dimensions are (depth, time, lat, lon), and CDO needs time to be the first",
                          "ncpdq -a time,depth,lat,lon in.nc out.nc"),
    "text": (("run", "lat", "lon"), ("run",), "the file has a coordinate of text, run, with which CDO cannot open it",
             "ncks -C -x -v run in.nc out.nc"),
}


@pytest.mark.parametrize("layout", list(MENDED))
def test_the_reason_and_a_command_that_puts_it_right(tmp_path, layout):
    dims, text, reason, command = MENDED[layout]
    path = write(tmp_path / "in.nc", dims, text=text)
    said = cdo_check.unreadable(path, ["thetao"])
    assert said.startswith("CDO, which OceanVal reads model files with, cannot read thetao in in.nc: ")
    assert reason in said
    assert re.search(r"with: (.*)$", said).group(1) == command
    subprocess.run(command, shell=True, check=True, cwd=tmp_path, capture_output=True)
    mended = str(tmp_path / "out.nc")
    assert cdo_check.unreadable(mended, ["thetao"]) is None
    shown = subprocess.run(["cdo", "-s", "showname", mended], capture_output=True, text=True)
    assert "thetao" in shown.stdout.split()
    # the values are those there were
    with netCDF4.Dataset(path) as before, netCDF4.Dataset(mended) as after:
        assert np.array_equal(np.sort(np.ravel(before["thetao"][:])), np.sort(np.ravel(after["thetao"][:])))
        if "time" in dims:
            assert after["thetao"].dimensions[0] == "time"
            assert np.array_equal(before["time"][:], after["time"][:])


class TestNoCommand:
    def test_a_grid_in_pieces(self, tmp_path):
        path = write(tmp_path / "in.nc", ("time", "depth", "tile", "j", "i"))
        said = cdo_check.unreadable(path, ["thetao"])
        assert "5 dimensions" in said and "in 3 pieces (its dimension tile)" in said and "e.g. with" not in said

    def test_an_extra_dimension_of_several(self, tmp_path):
        said = cdo_check.unreadable(write(tmp_path / "in.nc", ("member", "time", "depth", "lat", "lon")), ["thetao"])
        assert "5 dimensions (member," in said and said.endswith("at most 4.")

    def test_what_cdo_says_of_anything_else(self, tmp_path, monkeypatch):
        path = write(tmp_path / "in.nc", ("time", "face", "layer"))
        monkeypatch.setattr(cdo_check, "_showname", lambda path: (
            {"x"}, 0, "cdi  warning (cdf_read_xcoord): Unsupported array structure, skipped variable thetao!"))
        said = cdo_check.unreadable(path, ["thetao"])
        assert "how it is laid out (time, face, layer). It says: cdi warning" in said and "e.g. with" not in said


class TestNeverInDoubt:
    @pytest.fixture
    def bad(self, tmp_path):
        return write(tmp_path / "in.nc", ("lat", "lon", "time"))

    def test_an_ordinary_file_and_a_name_it_does_not_have(self, tmp_path, bad):
        assert cdo_check.unreadable(write(tmp_path / "good.nc", ("time", "depth", "lat", "lon")), ["thetao"]) is None
        assert cdo_check.unreadable(bad, ["thetao"]) is not None
        assert cdo_check.unreadable(bad, ["so"]) is None

    def test_no_cdo(self, bad, tmp_path, monkeypatch):
        monkeypatch.setenv("PATH", str(tmp_path))
        assert cdo_check.unreadable(bad, ["thetao"]) is None

    @pytest.mark.parametrize("script", ["sleep 30", "kill -SEGV $$", "echo other"])
    def test_a_cdo_that_hangs_crashes_or_says_nothing_of_it(self, bad, tmp_path, monkeypatch, script):
        (tmp_path / "bin").mkdir()
        fake = tmp_path / "bin/cdo"
        fake.write_text(f"#!/bin/sh\n{script}\n")
        fake.chmod(0o755)
        monkeypatch.setenv("PATH", f"{fake.parent}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setattr(cdo_check, "TIMEOUT", 1)
        assert cdo_check.unreadable(bad, ["thetao"]) is None

    def test_what_is_not_a_file_or_not_netcdf(self, tmp_path):
        (tmp_path / "text.nc").write_text("x")
        for path in ("https://example.org/a.nc", str(tmp_path / "none.nc"), str(tmp_path / "text.nc")):
            assert cdo_check.unreadable(path, ["thetao"]) is None

    def test_cdo_is_asked_once_of_a_file(self, bad, monkeypatch):
        cdo_check.unreadable(bad, ["thetao"])
        monkeypatch.setattr(cdo_check.processes, "Popen", lambda *a, **k: pytest.fail("asked again"))
        assert cdo_check.unreadable(bad, ["thetao"]) is not None


def match(model_variable="thetao"):
    os.makedirs("obs", exist_ok=True)
    pd.DataFrame({"lon": [0.0], "lat": [52.0], "year": [2000], "month": [1], "day": [15], "observation": [1.0]}).to_csv(
        "obs/obs.csv", index=False)
    oceanval.add_point_comparison(name="temperature", source="mine", model_variable=model_variable, obs_path="obs")
    oceanval.matchup(sim_dir="sim", start=2000, end=2000, n_dirs_down=0, cores=1, ask=False, point_time_res=["year", "month"])


@pytest.fixture
def work(afresh, tmp_path):
    return tmp_path


EXTRA = ("record", "time", "depth", "lat", "lon")


class TestMatchup:
    @pytest.mark.parametrize("others", [None, {"so": ("time", "lat", "lon")}])
    def test_the_reason_is_raised(self, work, others):
        write("sim/out_2000.nc", EXTRA, others=others)
        with pytest.raises(ValueError, match="temperature: CDO, .* cannot read thetao in out_2000.nc.*ncwa -a record"):
            match()

    def test_a_variable_that_is_not_there(self, work):
        write("sim/out_2000.nc", EXTRA)
        with pytest.raises(ValueError, match="^No netCDF files found with any of the model variables.$"):
            match("nothere")


def located():
    rows = analysis.check_arguments({"Temperature": "thetao"}, {"Temperature": {"start": 2000, "end": 2000, "surface": True}}, None)
    for row in rows:
        row["as_missing"] = None
    analysis.locate_rows(rows, "sim", 0, [], [], None)
    return rows


class TestAnalyze:
    def test_the_reason_is_raised(self, work):
        write("sim/out_2000.nc", EXTRA)
        with pytest.raises(ValueError, match=r"Temperature \(thetao\): CDO, .*ncwa -a record"):
            located()

    def test_output_cdo_can_read_is_chosen(self, work):
        write("sim/a_bad_2000.nc", EXTRA)
        write("sim/b_good_2000.nc", ("time", "lat", "lon"))
        [row] = located()
        assert [os.path.basename(path) for path in row["files"]] == ["b_good_2000.nc"]

    def test_the_file_check(self, work):
        path = write("sim/out_2000.nc", EXTRA)
        with pytest.raises(model_check.CannotRead) as error:
            model_check.check({"sim_dir": "sim", "years": [2000, 2000], "rows": [], "files": {"p": [path]},
                               "out_dir": ".", "grids_of": [[path, "thetao"]]}, lambda event: None)
        assert model_check._short(error.value) == cdo_check.unreadable(path, ["thetao"])

    def test_the_page(self, work, browser):
        write("sim/out_2000.nc", EXTRA)
        app = App(cwd=str(work))
        app.start()
        page = browser.new_page(viewport={"width": 1400, "height": 1000})
        try:
            check = to_analyze_files(app)
            assert check["cannot_read"]
            code, reply = post(app, "/api/analyze_files")
            assert code == 409 and "ncwa -a record" in reply["error"]
            page.goto(app.url)
            page.wait_for_selector("#af-note:not([hidden])")
            assert page.inner_text("#af-note").strip() == cdo_check.unreadable("sim/out_2000.nc", ["thetao"])
            assert page.is_disabled("#af-continue")
        finally:
            page.close()
            app.close()


class TestCompatibility:
    def check(self, path):
        events = []
        compat_check.run(path, events.append, variable="thetao")
        return {e["key"]: (e["status"], e["message"]) for e in events if e["event"] == "row"}

    # with another variable, CDO opens the file and says it is fine
    @pytest.mark.parametrize("others", [None, {"so": ("time", "lat", "lon")}])
    def test_it_says_the_same(self, tmp_path, others):
        path = write(tmp_path / "in.nc", EXTRA, others=others)
        rows = self.check(path)
        assert rows["cdo"] == (compat_check.FAILED, cdo_check.unreadable(path, ["thetao"]))
        assert rows["regrid"][0] == compat_check.SKIPPED


def test_the_pieces_are_said_as_the_places_are(tmp_path):
    path = write(tmp_path / "in.nc", ("time", "depth", "tile", "j", "i"))
    assert extent.no_places_reason(path, "thetao") == extent.pieces_reason(path, "thetao")
