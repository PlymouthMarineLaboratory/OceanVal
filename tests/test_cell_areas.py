"""Spatial means of grids whose files have no cell areas or corners (oceanval.cell_areas), against areas known exactly."""

import os

import numpy as np
import pytest
import xarray as xr

from oceanval import analysis_series, area_figure, cell_areas, mean_method, totals
from oceanval.quiet_nc import nc

EAST = {"units": "degrees_east", "standard_name": "longitude"}
NORTH = {"units": "degrees_north", "standard_name": "latitude"}
TIMES = 2


def edges(values):
    middle = (values[1:] + values[:-1]) / 2
    return np.concatenate([[2 * values[0] - middle[0]], middle, [2 * values[-1] - middle[-1]]])


def turned(rlon, rlat, pole=40.0):
    """The true longitudes and latitudes of places on a globe with its pole moved to 0E and the latitude pole."""
    away, up = np.radians(rlon), np.radians(rlat)
    x, y, z = np.cos(up) * np.cos(away), np.cos(up) * np.sin(away), np.sin(up)
    tilt = np.radians(90 - pole)
    x, z = x * np.cos(tilt) + z * np.sin(tilt), z * np.cos(tilt) - x * np.sin(tilt)
    return np.degrees(np.arctan2(y, x)), np.degrees(np.arcsin(np.clip(z, -1, 1)))


def write(path, lon, lat, values, corners=None):
    """A file of values (y, x) at TIMES times, the second twice the first, on a curvilinear grid."""
    held = np.stack([values * (step + 1) for step in range(TIMES)])
    out = xr.Dataset(
        {"tos": (("time", "y", "x"), held, {"coordinates": "nav_lon nav_lat", "units": "degC"})},
        coords={
            "nav_lon": (("y", "x"), lon, dict(EAST)), "nav_lat": (("y", "x"), lat, dict(NORTH)),
            "time": ("time", np.arange(TIMES) * 30.0 + 15, {"units": "days since 2000-01-01", "standard_name": "time"}),
        },
    )
    if corners is not None:
        for name, ends in zip(("nav_lon", "nav_lat"), corners):
            out[name].attrs["bounds"] = f"{name}_bnds"
            out[f"{name}_bnds"] = (("y", "x", "nv"), ends)
    out.to_netcdf(path, encoding={"tos": {"_FillValue": 1e20}, **{name: {"_FillValue": None} for name in ("nav_lon", "nav_lat")}})
    return str(path)


def mean(path):
    ds = nc.open_data(path, checks=False)
    return analysis_series.robust_spatial_mean(ds, "tos", TIMES)


def average(values, areas):
    there = np.isfinite(values)
    return np.average(values[there], weights=areas[there])


@pytest.fixture
def coast():
    """A stretched grid on a turned globe with a ragged coast, near which the values are highest: its longitudes,
    latitudes, values, true areas, and the corners of its cells."""
    rlon, rlat = np.cumsum(np.linspace(0.05, 0.4, 60)), 30 + np.cumsum(np.linspace(0.3, 0.05, 50))
    ends = edges(rlon), edges(rlat)
    areas = np.diff(np.sin(np.radians(ends[1])))[:, None] * np.radians(np.diff(ends[0]))[None, :] * cell_areas.RADIUS**2
    lon, lat = turned(*np.meshgrid(rlon, rlat))
    row, column = np.indices(lon.shape)
    shore = 10 + 6 * np.sin(row / 3) + 3 * (row % 4)
    values = np.where(column > shore, 1 + 20 * np.exp(-(column - shore) / 2), np.nan)
    around = turned(*np.meshgrid(*ends))
    corners = [np.stack([v[:-1, :-1], v[:-1, 1:], v[1:, 1:], v[1:, :-1]], axis=-1) for v in around]
    return lon, lat, values, areas, corners


def test_the_areas_are_those_of_the_cells(coast):
    lon, lat, _, areas, _ = coast
    np.testing.assert_allclose(cell_areas.areas(lon, lat), areas, rtol=0.03)
    np.testing.assert_allclose(cell_areas.areas(lon, lat)[1:-1, 1:-1], areas[1:-1, 1:-1], rtol=1e-3)


def test_the_rows_worked_on_at_once_make_no_difference(coast, monkeypatch):
    lon, lat, *_ = coast
    whole = cell_areas.areas(lon, lat)
    monkeypatch.setattr(cell_areas, "ROWS", 7)
    np.testing.assert_array_equal(cell_areas.areas(lon, lat), whole)


def test_no_water_beside_land_is_lost(coast, tmp_path):
    lon, lat, values, areas, _ = coast
    got, record = mean(write(tmp_path / "coast.nc", lon, lat, values))
    true = average(values, areas)
    assert record["route"] == mean_method.CENTRES
    assert got == pytest.approx([true, 2 * true], rel=1e-3)
    # neither counting every cell the same nor what regridding gave is near it
    assert abs(np.nanmean(values) / true - 1) > 0.1


def cdo_values(path, *commands):
    """What CDO gives of path, with nothing of OceanVal's."""
    ds = nc.open_data(path, checks=False)
    for command in commands:
        ds.cdo_command(command)
    ds.set_precision("F64")
    ds.run()
    data = ds.to_xarray()
    return np.squeeze(data[[name for name in data.data_vars if "bnds" not in name][0]].values)


def polygons(corners):
    """The areas (m2) of the cells with corners, by the angles at them on the globe (Girard)."""
    points = np.moveaxis(cell_areas._globe(*corners), -2, 0)
    total = np.zeros(points.shape[1:-1])
    for before, own, after in zip(np.roll(points, 1, axis=0), points, np.roll(points, -1, axis=0)):
        one, other = np.cross(own, before), np.cross(own, after)
        total += np.arctan2(np.linalg.norm(np.cross(one, other), axis=-1), (one * other).sum(axis=-1))
    return (total - np.pi * (len(points) - 2)) * cell_areas.RADIUS**2


@pytest.mark.parametrize("kind", ["good", "tiny", "halo"])
def test_corners_in_the_file_are_used_as_they_are(coast, tmp_path, kind, capsys):
    """Right or wrong: wrong ones are a fault of the data. The mean and the total are those the corners give, and are said to be."""
    lon, lat, values, areas, corners = coast
    if kind == "tiny":
        # cells far smaller than their steps, the more so the nearer the shore
        size = np.broadcast_to(np.linspace(0.05, 0.5, lon.shape[1]), lon.shape)[..., None]
        corners = [one[..., None] + (ends - one[..., None]) * size for one, ends in zip((lon, lat), corners)]
    elif kind == "halo":
        # the last column's 15 times too long, as some global grids' halos are
        corners = [ends.copy() for ends in corners]
        for ends, one in zip(corners, (lon, lat)):
            ends[:, -1:] = one[:, -1:, None] + 15 * (ends[:, -1:] - one[:, -1:, None])
    path = write(tmp_path / "corners.nc", lon, lat, values, corners)
    got, record = mean(path)
    assert record["route"] == mean_method.CORNERS
    assert mean_method.statement(record).endswith("worked out from the cell corners in the model's files.")
    assert mean_method.speak_up(record) == "" and "corner" not in capsys.readouterr().out
    # as CDO gives it with nothing of OceanVal's
    ds = nc.open_data(path, checks=False)
    ds.cdo_command("setmissval,1e20")
    ds.spatial_mean()
    ds.run()
    np.testing.assert_array_equal(got, np.ravel(ds.to_xarray()["tos"].values).astype("float64"))
    # as the corners give it, worked out here
    given = polygons(corners)
    assert got[0] == pytest.approx(average(values, given), rel=1e-4)
    if kind == "good":
        assert got[0] == pytest.approx(average(values, areas), rel=1e-3)
    else:
        # and not as the true areas do
        assert abs(got[0] / average(values, areas) - 1) > 0.01
    # the total is over CDO's own areas
    there = np.isfinite(values)
    area = cdo_values(path, "gridarea -select,name=tos,timestep=1")
    np.testing.assert_allclose(area, given, rtol=1e-3)
    found = totals.field_series(nc.open_data(path, checks=False), "tos")
    assert found.attrs["mean_method"]["route"] == mean_method.CORNERS
    assert found.area.tolist() == pytest.approx([area[there].sum()] * 2, rel=1e-6)
    assert found.total.tolist() == pytest.approx([(values * area)[there].sum(), 2 * (values * area)[there].sum()], rel=1e-6)


@pytest.mark.parametrize("kind", ["missing", "placeholder"])
def test_cells_with_no_place_are_not_counted(coast, tmp_path, kind):
    lon, lat, values, areas, _ = coast
    row, column = np.indices(lon.shape)
    nowhere = np.isnan(values) & (column < 8)
    nowhere[40:, 30:] = True
    lon, lat = (np.where(nowhere, np.nan if kind == "missing" else -1.0, one) for one in (lon, lat))
    # a model can have a value in them: 0, in the Baltic's
    held = np.where(nowhere, 0.0, values)
    path = write(tmp_path / "places.nc", lon, lat, held)
    got, _ = mean(path)
    # (a cell beside one with no place is taken to reach as far on that side as on the other)
    assert got[0] == pytest.approx(average(np.where(nowhere, np.nan, values), areas), rel=3e-3)


def globe(ny=45, nx=90):
    lon, lat = (np.arange(nx) + 0.5) * 360 / nx, -90 + (np.arange(ny) + 0.5) * 180 / ny
    lon, lat = np.meshgrid(lon, lat)
    values = 20 * np.cos(np.radians(lat)) + 3 * np.sin(np.radians(lon)) + np.where(lat > 0, 5, 0)
    ends = edges(lat[:, 0])
    return lon, lat, values, np.diff(np.sin(np.radians(ends)))[:, None] * np.ones(lon.shape)


def test_a_halo_and_a_fold_are_counted_once(tmp_path):
    lon, lat, values, areas = globe()
    true = average(values, areas)

    def folded(one):
        # the last two rows again, the other way round, as north of a tripolar grid's fold, then a column of halo at each side
        one = np.concatenate([one, one[-1:, ::-1], one[-2:-1, ::-1]])
        return np.concatenate([one[:, -1:], one, one[:, :1]], axis=1)

    # the fold's rows are where they are in the grid: beside the cells on the other side of the pole
    turned_lon = np.concatenate([lon, lon[-1:, ::-1], lon[-2:-1, ::-1]])
    turned_lon = np.concatenate([turned_lon[:, -1:], turned_lon, turned_lon[:, :1]], axis=1)
    got, _ = mean(write(tmp_path / "fold.nc", turned_lon, folded(lat), folded(values)))
    assert got[0] == pytest.approx(true, rel=1e-3)
    # the copy with a value is the one counted, whichever it is
    held = folded(values)
    held[:, 0] = np.nan
    held[-2:] = np.nan
    again, _ = mean(write(tmp_path / "empty.nc", turned_lon, folded(lat), held))
    assert again[0] == pytest.approx(true, rel=1e-3)


def test_the_poles_and_the_dateline(tmp_path):
    lon, lat = np.meshgrid(np.arange(-180, 180, 4.0), np.arange(-90, 90.1, 3.0))
    values = np.abs(lat) + 5 * np.cos(np.radians(lon - 30))
    ends = np.clip(edges(lat[:, 0]), -90, 90)
    areas = np.diff(np.sin(np.radians(ends)))[:, None] * np.ones(lon.shape)
    for name, first in (("dateline", 0), ("greenwich", 45)):
        path = write(tmp_path / f"{name}.nc", *(np.roll(one, first, axis=1) for one in (lon, lat, values)))
        got, _ = mean(path)
        assert got[0] == pytest.approx(average(values, areas), rel=1e-3), name


def test_an_inlet_a_cell_wide_between_cells_with_no_place(coast):
    lon, lat, _, areas, _ = coast
    lon, lat = lon.copy(), lat.copy()
    for one in (lon, lat):
        one[20, :10] = one[22, :10] = np.nan
    found = cell_areas.areas(lon, lat)
    assert found[21, 3] == pytest.approx(areas[21, 3], rel=0.05)
    assert (found[20, :10] == 0).all()


def test_a_box_of_the_grid(coast, tmp_path):
    lon, lat, values, areas, _ = coast
    box = [float(np.quantile(lon, 0.2)), float(np.quantile(lon, 0.8))], [float(np.quantile(lat, 0.2)), float(np.quantile(lat, 0.8))]
    ds = nc.open_data(write(tmp_path / "coast.nc", lon, lat, values), checks=False)
    got, _ = analysis_series.robust_spatial_mean(analysis_series._box(ds, *box), "tos", TIMES)
    inside = (lon >= box[0][0]) & (lon <= box[0][1]) & (lat >= box[1][0]) & (lat <= box[1][1])
    assert got[0] == pytest.approx(average(np.where(inside, values, np.nan), areas), rel=5e-3)


def test_axes_of_uneven_steps_are_left_to_cdo(tmp_path):
    lon, lat = np.cumsum(np.linspace(0.1, 2, 30)), 40 + np.cumsum(np.linspace(1.5, 0.1, 25))
    values = np.add.outer(lat, lon)
    path = str(tmp_path / "axes.nc")
    xr.Dataset(
        {"tos": (("time", "lat", "lon"), np.stack([values, 2 * values]))},
        coords={"lon": ("lon", lon, EAST), "lat": ("lat", lat, NORTH), "time": ("time", [0.0, 1.0], {"units": "days since 2000-01-01"})},
    ).to_netcdf(path)
    got, record = mean(path)
    areas = np.diff(np.sin(np.radians(edges(lat))))[:, None] * np.diff(edges(lon))[None, :]
    assert record["route"] == mean_method.AXES and got[0] == pytest.approx(average(values, areas), rel=1e-3)
    assert cell_areas.centre_areas(path, "tos") is None


def test_no_areas_are_made_up(tmp_path):
    lon, lat = np.linspace(0, 5, 20), np.linspace(50, 52, 20)
    row = write(tmp_path / "row.nc", lon[None], lat[None], np.arange(20.0)[None])
    assert cell_areas.centre_areas(row, "tos") is None
    mesh = str(tmp_path / "mesh.nc")
    xr.Dataset(
        {"tos": ("cell", np.arange(20.0), {"coordinates": "lon lat"})}, coords={"lon": ("cell", lon, EAST), "lat": ("cell", lat, NORTH)}
    ).to_netcdf(mesh)
    assert cell_areas.centre_areas(mesh, "tos") is None


def test_the_areas_of_a_grid_are_worked_out_once(coast, tmp_path, monkeypatch):
    lon, lat, values, *_ = coast
    # a grid of its own, that no other test has
    first, second = (write(tmp_path / f"{name}.nc", lon + 1, lat, values * name) for name in (1, 3))
    made = []
    real = cell_areas.areas
    monkeypatch.setattr(cell_areas, "areas", lambda *a: made.append(None) or real(*a))
    one, other = mean(first)[0], mean(second)[0]
    assert len(made) == 1
    assert other == pytest.approx(3 * one, rel=1e-5)
    # the file of them is made again if it has gone
    for path in cell_areas._files.values():
        if os.path.exists(path):
            os.remove(path)
    assert mean(first)[0] == pytest.approx(one, rel=1e-9)
    assert len(made) == 1


def test_one_cell_of_a_mesh_is_not_its_mean(tmp_path):
    # what CDO makes of the surface of SCHISM's output, whose nodes it takes for levels: the first node alone
    for name, attributes in (("mesh", {"mesh": "SCHISM_hgrid", "location": "node"}), ("column", {})):
        path = str(tmp_path / f"{name}.nc")
        xr.Dataset(
            {"salt": (("time", "node"), [[32.0]], attributes)},
            coords={"time": ("time", [15.0], {"units": "days since 2000-01-01", "standard_name": "time"})},
        ).to_netcdf(path)
        assert cell_areas.one_cell_of_a_mesh(path, "salt") == (name == "mesh")
    with pytest.raises(analysis_series.NoMean, match="one of its cells"):
        analysis_series.robust_spatial_mean(nc.open_data(str(tmp_path / "mesh.nc"), checks=False), "salt", 1)


class TestTheCellShown:
    """The cell the report's page of how spatial means are calculated draws (cell_areas.example, oceanval.area_figure)."""

    def test_it_is_one_of_the_grid_with_its_area(self, coast, tmp_path):
        lon, lat, values, areas, _ = coast
        found = cell_areas.example(write(tmp_path / "coast.nc", lon, lat, values), "tos")
        away = np.hypot(lon - found["lon"][2][2], lat - found["lat"][2][2])
        j, i = np.unravel_index(away.argmin(), away.shape)
        assert away[j, i] < 1e-5 and np.isfinite(values[j, i])
        np.testing.assert_allclose(found["lon"], lon[j - 2:j + 3, i - 2:i + 3], atol=1e-5)
        assert found["area_km2"] == pytest.approx(areas[j, i] / 1e6, rel=5e-3)
        # what is drawn is the cell the mean was weighted by
        a, b = area_figure.sides(area_figure.centres(found))
        assert abs(a[0] * b[1] - a[1] * b[0]) == pytest.approx(found["area_km2"], rel=1e-3)
        caption = area_figure.caption(found, "Temperature")
        assert "the model's own grid (Temperature)" in caption and "generic" not in caption

    def test_the_record_of_a_mean_has_it(self, coast, tmp_path):
        lon, lat, values, _, corners = coast
        for ends, has in ((None, True), (corners, False)):
            ds = nc.open_data(write(tmp_path / f"{has}.nc", lon, lat, values, ends), checks=False)
            _, record = analysis_series.robust_spatial_mean(ds, "tos", TIMES, facts=True)
            assert ("example" in record) is has
        info = {"variables": [{"name": "Temperature", "long_term": {"layers": {"surface": {"title": "Surface", "mean_method": record}}}}]}
        assert mean_method.example(info) == (None, "")

    def test_there_is_none_on_a_tiny_grid(self, coast, tmp_path):
        lon, lat, values, *_ = coast
        path = write(tmp_path / "tiny.nc", lon[:4, 30:40], lat[:4, 30:40], values[:4, 30:40])
        assert cell_areas.centre_areas(path, "tos") and cell_areas.example(path, "tos") is None

    def test_a_generic_one_says_so(self):
        import matplotlib.pyplot as plt

        figure = area_figure.draw(None)
        assert "Generic example" in figure.get_suptitle()
        plt.close(figure)
        assert "generic example, not this model's grid" in area_figure.caption(None)
