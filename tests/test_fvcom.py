"""Raw FVCOM output in matchups: found from its files (oceanval.fvcom.is_fvcom),
opened by nctoolkit's open_fvcom, and matched up on its own mesh, with the
depths of its sigma layers worked out from its files."""

import glob
import os

import netCDF4
import numpy as np
import pandas as pd
import pytest
import xarray as xr

import oceanval
from oceanval import fvcom


# 2012-01-01 in FVCOM's modified julian days
MJD_2012 = 55927
N_TIMES = 3


def _make_fvcom(path):
    """
    A small FVCOM file: a 0.1 degree mesh over 5-4W, 50-51N with its north-east
    corner cut out, and salinity equal to 30 + 0.02 * depth + 0.1 * time step
    """
    lons = np.round(np.arange(-5.0, -3.95, 0.1), 6)
    lats = np.round(np.arange(50.0, 51.05, 0.1), 6)
    glon, glat = np.meshgrid(lons, lats)
    keep = ~((glon > -4.45) & (glat > 50.55))
    index = np.full(glon.shape, -1)
    index[keep] = np.arange(keep.sum())
    triangles = []
    for j in range(len(lats) - 1):
        for i in range(len(lons) - 1):
            a, b = index[j, i], index[j, i + 1]
            c, d = index[j + 1, i], index[j + 1, i + 1]
            if min(a, b, c, d) >= 0:
                triangles += [[a, b, d], [a, d, c]]
    nv = np.array(triangles).T + 1
    lon, lat = glon[keep], glat[keep]
    n_node = len(lon)

    siglay = np.repeat((-(np.arange(5) + 0.5) / 5)[:, None], n_node, axis=1)
    h = 20 + 200 * (lon + 5)
    steps = np.arange(N_TIMES)
    depth = -siglay[None, :, :] * h[None, None, :]
    salinity = 30 + 0.02 * depth + 0.1 * steps[:, None, None]

    # written with netCDF4, as xarray will not create a 2D variable named after its dimension
    with netCDF4.Dataset(path, "w") as ds:
        ds.createDimension("node", n_node)
        ds.createDimension("nele", nv.shape[1])
        ds.createDimension("three", 3)
        ds.createDimension("siglay", 5)
        ds.createDimension("time", None)

        def add(name, dims, values, dtype="f4", **attrs):
            var = ds.createVariable(name, dtype, dims)
            var[:] = values
            var.setncatts(attrs)

        add("lon", ("node",), lon, units="degrees_east", long_name="nodal longitude")
        add("lat", ("node",), lat, units="degrees_north", long_name="nodal latitude")
        add("nv", ("three", "nele"), nv, dtype="i4")
        add("siglay", ("siglay", "node"), siglay, long_name="Sigma Layers", positive="up")
        add("h", ("node",), h, units="m", long_name="Bathymetry")
        add("time", ("time",), MJD_2012 + steps, units="days since 1858-11-17 00:00:00")
        # FVCOM's integer time has units xarray cannot decode
        add("Itime2", ("time",), np.zeros(N_TIMES), dtype="i4", units="msec since 00:00:00")
        add(
            "zeta", ("time", "node"), np.zeros((N_TIMES, n_node)),
            units="meters", long_name="Water Surface Elevation", coordinates="lon lat",
        )
        add(
            "salinity", ("time", "siglay", "node"), salinity,
            units="1e-3", long_name="salinity", coordinates="lon lat",
        )
    return path


def _salinity(lon, depth, step):
    """Salinity at a node of the synthetic mesh, with depth limited to its layer centres"""
    h = 20 + 200 * (np.asarray(lon) + 5)
    depth = np.clip(depth, 0.1 * h, 0.9 * h)
    return 30 + 0.02 * depth + 0.1 * step


@pytest.fixture(scope="module")
def fvcom_file(tmp_path_factory):
    sim_dir = tmp_path_factory.mktemp("fvcom_sim")
    return _make_fvcom(str(sim_dir / "fvcom_test_0001.nc"))


class TestTellingFVCOMApart:
    def test_raw_fvcom_output_is_found(self, fvcom_file):
        assert fvcom.is_fvcom(fvcom_file)

    def test_other_files_are_not_taken_for_it(self, tmp_path):
        path = str(tmp_path / "grid.nc")
        xr.Dataset({"t": (("lat", "lon"), np.zeros((2, 2)))}, coords={"lat": [0, 1], "lon": [0, 1]}).to_netcdf(path)
        assert not fvcom.is_fvcom(path)
        assert not fvcom.is_fvcom(str(tmp_path / "missing.nc"))

    def test_the_mesh_is_what_tells(self):
        assert fvcom.has_mesh(["time", "node", "nele", "siglay"], ["nv", "temp"])
        # regridded FVCOM output keeps its attributes but not its mesh
        assert not fvcom.has_mesh(["time", "node", "nele"], ["temp"])
        assert not fvcom.has_mesh(["time", "lat", "lon"], ["nv"])

    def test_it_is_opened_on_its_mesh_with_only_the_variables_needed(self, fvcom_file):
        ds = fvcom.open_model(fvcom_file, ["salinity"])
        assert ds.fvcom
        # open_fvcom converts every value it opens: zeta and u are not, nor the thickness unless asked for
        assert ds.variables == ["salinity"]
        assert len(ds.levels) == 5
        ds = fvcom.open_model(fvcom_file, ["salinity"], thickness=True)
        assert sorted(ds.variables) == sorted(["salinity", fvcom.THICKNESS])

    def test_the_thickness_of_its_layers(self, fvcom_file):
        ds = fvcom.thickness_dataset(fvcom_file, "salinity")
        assert ds.variables == [fvcom.THICKNESS]
        with xr.open_dataset(ds[0]) as found:
            values = found[fvcom.THICKNESS].values.squeeze()
            lon = found.lon.values
        # five even layers of h = 20 + 200 * (lon + 5), with no free surface
        np.testing.assert_allclose(values, np.repeat(((20 + 200 * (lon + 5)) / 5)[None, :], 5, axis=0), rtol=1e-5)


# observation locations are nodes of the synthetic mesh, away from its edges
SURFACE_POINTS = [(-4.8, 50.2), (-4.6, 50.7), (-4.2, 50.3), (-4.9, 50.9)]


@pytest.fixture(scope="module")
def fvcom_matchups(fvcom_file, tmp_path_factory):
    obs_root = tmp_path_factory.mktemp("fvcom_obs")
    out_dir = str(tmp_path_factory.mktemp("fvcom_out"))
    # observations on 2012-01-02, the second time step
    date = {"year": 2012, "month": 1, "day": 2}

    surface = pd.DataFrame(SURFACE_POINTS, columns=["lon", "lat"]).assign(observation=30.0, **date)
    os.makedirs(obs_root / "surf")
    surface.to_csv(obs_root / "surf" / "obs.csv", index=False)

    oceanval.reset()
    oceanval.add_point_comparison(
        name="salinity", source="surf", model_variable="salinity",
        obs_path=str(obs_root / "surf"),
    )
    # nothing is said of FVCOM: matchup finds it
    oceanval.matchup(
        sim_dir=os.path.dirname(fvcom_file),
        start=2012,
        end=2012,
        n_dirs_down=0,
        ask=False,
        cores=1,
        out_dir=out_dir,
    )
    yield out_dir

    oceanval.reset()


def _read_point(out_dir, layer, source):
    return pd.read_csv(
        f"{out_dir}/oceanval_matchups/point/{layer}/salinity/{source}/{source}_{layer}_salinity.csv"
    )


def test_fvcom_surface_matchup(fvcom_matchups):
    df = _read_point(fvcom_matchups, "surface", "surf")
    assert len(df) == len(SURFACE_POINTS)
    np.testing.assert_allclose(df.model, _salinity(df.lon, 0, 1), atol=1e-3)


def test_layers_with_the_same_value_are_kept_apart(tmp_path, monkeypatch):
    """In well mixed water nctoolkit dropped layers with the very value of another, and gave those left the depths of others."""
    monkeypatch.chdir(tmp_path)
    os.makedirs("sim")
    os.makedirs("obs")
    layers = np.array([30.0, 31, 31, 31, 34])
    with netCDF4.Dataset(_make_fvcom("sim/fvcom_test_0001.nc"), "a") as data:
        data["salinity"][:] = np.broadcast_to(layers[None, :, None], data["salinity"].shape)
    # at this node h is 60 m, in five layers of 12 m
    depths = np.array([12, 24, 36, 48, 51.0])
    observed = np.interp(depths, np.arange(6, 60, 12), layers)
    pd.DataFrame(dict(lon=-4.8, lat=50.2, year=2012, month=1, day=2, depth=depths, observation=observed)).to_csv(
        "obs/obs.csv", index=False
    )
    oceanval.reset()
    oceanval.add_point_comparison(name="salinity", source="mine", model_variable="salinity", obs_path="obs", vertical=True)
    # (the second is read from the cache)
    for _ in range(2):
        oceanval.matchup(
            sim_dir="sim", start=2012, end=2012, n_dirs_down=0, ask=False, cores=1, skip_unfinished=False, cache=True, overwrite=True
        )
        [path] = glob.glob("oceanval_matchups/point/**/salinity/**/*.csv", recursive=True)
        got = pd.read_csv(path)
        assert len(got) == len(depths)
        np.testing.assert_allclose(got.model, got.observation, atol=1e-4)


@pytest.mark.parametrize("name", ["fvcom", "fvcom_res", "fvcom_min_depth", "fvcom_max_depth", "fvcom_dz"])
def test_the_old_fvcom_arguments_say_they_are_gone(name):
    with pytest.raises(TypeError, match=f"no longer takes {name}"):
        oceanval.matchup(sim_dir=".", start=2012, end=2012, **{name: True})


def test_other_unknown_arguments_are_still_refused():
    with pytest.raises(TypeError, match="unexpected keyword argument 'colour'"):
        oceanval.matchup(sim_dir=".", start=2012, end=2012, colour="red")
