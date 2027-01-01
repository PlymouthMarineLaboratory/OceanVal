"""What the reports say of how a mean or a total over the domain was worked out (oceanval.mean_method): each route has its own
words, the one said is the one taken, and the numbers beside it are right (against numpy)."""

import json
import os

import numpy as np
import pytest
import xarray as xr

from oceanval import analysis_series, extent, mean_method, totals
from oceanval.quiet_nc import nc
from test_cell_areas import EAST, NORTH, TIMES, coast, edges, write  # noqa: F401 (coast is a fixture)

ROUTES = {
    mean_method.AREAS: "given in the model's files", mean_method.CORNERS: "from the cell corners in the model's files",
    mean_method.AXES: "longitudes and latitudes", mean_method.PROJECTION: "map projection",
    mean_method.CENTRES: "because the model's files have no cell areas or corners that can be read",
    mean_method.MESH: "triangles of the model's mesh",
}


def taken(path, key="tos"):
    return analysis_series.robust_spatial_mean(nc.open_data(path, checks=False), key, TIMES, facts=True)[1]


def of_the(record, areas, there):
    """Whether the record's numbers are those of the cells there, of areas in m2."""
    assert record["cells"] == [there.sum()] * 2
    assert record["area_km2"] == pytest.approx([areas[there].sum() / 1e6] * 2, rel=5e-3)


class TestTheWords:
    def test_each_route_has_its_own(self):
        said = {route: mean_method.statement({"route": route}) for route in ROUTES}
        assert len(set(said.values())) == len(ROUTES)
        for route, words in ROUTES.items():
            assert words in said[route] and said[route].startswith("The domain mean is weighted by the areas")
            assert said[route].count(". ") == 0
            assert mean_method.statement({"route": route}, "total").startswith("The total sums each value")

    def test_a_regridded_mean_is_approximate(self):
        text = mean_method.statement({"route": mean_method.REGRIDDED, "res": [0.1, 0.05]})
        assert "approximate" in text and "0.1 by 0.05 degree" in text

    def test_one_that_was_not_worked_out_says_why(self):
        assert mean_method.text({"route": mean_method.NONE, "why": "the reason."}) == "There is no domain mean: the reason."

    def test_results_of_before_are_never_guessed(self):
        for record in (None, {}):
            assert "not recorded" in mean_method.text(record)
        old = {"layers": {"surface": {"title": "Surface"}}, "regions": []}
        assert "not recorded" in mean_method.series_text(old)

    def test_the_terminal_only_hears_what_it_should(self):
        quiet = [route for route in ROUTES if not mean_method.speak_up({"route": route})]
        assert set(quiet) == set(ROUTES)
        assert mean_method.speak_up({"route": mean_method.REGRIDDED, "res": [1, 1]})
        assert mean_method.speak_up({"route": mean_method.NONE, "why": "x"})

    def test_simulations_done_differently(self):
        one, two = {"route": mean_method.AXES, "cells": [5, 5], "area_km2": [2.0, 2.0]}, {"route": mean_method.CENTRES}
        assert mean_method.DIFFERENT not in mean_method.simulations_text({"A": {"Surface": one}, "B": {"Surface": {**one, "cells": [6, 6]}}})
        text = mean_method.simulations_text({"A": {"Surface": one}, "B": {"Surface": two}})
        assert text.startswith(mean_method.DIFFERENT) and "**A**" in text and "**B**" in text


def series(route, **more):
    """A time series as INFO_FILE has one, whose mean was by route."""
    return {"layers": {"surface": {"title": "Surface", "mean_method": {"route": route, **more}}}, "regions": []}


class TestThePage:
    """The report's page of how spatial means are calculated (mean_method.PAGE)."""

    @staticmethod
    def info(**records):
        return {"variables": [{"name": name, "long_term": series(**record)} for name, record in records.items()]}

    @pytest.mark.parametrize("route", [*ROUTES, mean_method.REGRIDDED])
    def test_what_is_said_of_a_mean_links_to_it(self, route):
        more = {"res": [0.1, 0.1]} if route == mean_method.REGRIDDED else {}
        made, link = series(route, **more), f"({mean_method.PAGE}.html)"
        assert mean_method.series_text(made).count(link) == 1
        assert mean_method.series_text({"A": made, "B": series(mean_method.AREAS)}).count(link) == 1
        assert mean_method.overview_text({"Temperature": {"long_term": made}}).count(link) == 1
        assert mean_method.community_text({"mean_method": {"": {"route": route, **more}}}).count(link) == 1
        # validate's report says the same of its totals, and has no such page
        assert link not in mean_method.text({"route": route, **more}, "total")

    def test_there_is_no_link_with_no_mean(self):
        assert mean_method.PAGE not in mean_method.series_text(series(mean_method.NONE, why="the reason."))

    @pytest.mark.parametrize("route, words", [
        (mean_method.AREAS, "the areas of the grid cells"), (mean_method.CORNERS, "the corners of the grid cells"),
        (mean_method.AXES, "the longitudes and latitudes of a regular grid"), (mean_method.PROJECTION, "the map projection"),
    ])
    def test_cdo_has_what_it_needs(self, route, words):
        text = mean_method.done(self.info(Temperature={"route": route}))
        assert "sufficient information for Climate Data Operators (CDO) to calculate spatial averages accurately" in text
        assert words in text and "estimated" not in text and "FVCOM" not in text

    def test_by_the_centres(self):
        info = self.info(Temperature={"route": mean_method.CENTRES}, Salinity={"route": mean_method.CENTRES})
        text = mean_method.done(info)
        assert text.startswith("**Temperature** (surface); **Salinity** (surface): The averages")
        assert "estimated from the positions of the cell centres" in text and "3. **Each year in a long-term time series**" in text
        for other in ("`pm`", "regridded", "sufficient", "seasonal", "phenology", "Regions", "total over"):
            assert other not in text
        assert mean_method.routes(info) == {mean_method.CENTRES}

    def test_on_the_mesh_of_fvcom(self):
        text = mean_method.done(self.info(u={"route": mean_method.MESH, "mesh": "nele"}))
        assert "area of each triangle" in text and "a third of the area" not in text
        info = self.info(u={"route": mean_method.MESH, "mesh": "nele"}, temp={"route": mean_method.MESH, "mesh": "node"})
        assert "a third of the area of each triangle" in mean_method.done(info) and mean_method.mesh_parts(info) == ["nele", "node"]

    def test_each_mean_is_under_its_own_way(self):
        info = self.info(
            Temperature={"route": mean_method.CENTRES}, Salinity={"route": mean_method.ROMS},
            Nitrate={"route": mean_method.REGRIDDED, "res": [0.1, 0.1]},
        )
        ways = mean_method.done(info).split("\n\n")
        assert ways[0].startswith("**Temperature** (surface): ") and "estimated from the positions" in ways[0]
        assert ways[1].startswith("**Salinity** (surface): ") and "`pm`" in ways[1]
        assert ways[2].startswith("**Nitrate** (surface): ") and "regular 0.1 by 0.1 degree longitude-latitude grid" in ways[2]

    def test_the_table_has_each_once(self):
        made = {"cells": [5, 6], "area_km2": [2.0, 2.0]}
        rough, known = series(mean_method.CENTRES, **made), series(mean_method.ROMS, **made)
        rows = mean_method.table({"variables": [
            {"name": "Temperature", "long_term": rough, "seasonal": rough}, {"name": "Salinity", "long_term": known},
        ]})
        assert rows[0] == {
            "Variable": "Temperature", "Layer": "Surface", "Areas": "estimated from the cell centres", "Cells": "5 to 6",
            "Area (km<sup>2</sup>)": "2",
        }
        assert len(rows) == 2 and rows[1]["Areas"] == "from ROMS's pm and pn"
        rows = mean_method.table({"variables": [{"name": "Temperature", "sims": {"A": {"long_term": rough}, "B": {"long_term": known}}}]})
        assert [row["Simulation"] for row in rows] == ["A", "B"]


class TestTheRouteTaken:
    def test_the_file_has_areas(self, coast, tmp_path):
        lon, lat, values, areas, _ = coast
        path = write(tmp_path / "bare.nc", lon, lat, values)
        with xr.open_dataset(path, decode_times=False) as ds:
            ds = ds.load()
        # areas that no other route gives
        ds["areacello"] = (("y", "x"), areas * 2, {"units": "m2", "standard_name": "cell_area"})
        ds.tos.attrs["cell_measures"] = "area: areacello"
        ds.to_netcdf(tmp_path / "areas.nc", encoding={"tos": {"_FillValue": 1e20}, "areacello": {"_FillValue": None}})
        record = taken(str(tmp_path / "areas.nc"))
        assert record["route"] == mean_method.AREAS
        of_the(record, areas * 2, np.isfinite(values))

    def test_the_file_has_corners(self, coast, tmp_path):
        lon, lat, values, areas, corners = coast
        record = taken(write(tmp_path / "corners.nc", lon, lat, values, corners))
        assert record["route"] == mean_method.CORNERS
        of_the(record, areas, np.isfinite(values))
        assert record["no_values"] == np.isnan(values).sum() and "left_out" not in record

    def test_it_has_neither(self, coast, tmp_path):
        lon, lat, values, areas, _ = coast
        # a column again at the far edge, as a halo is, and a cell with a value and no place
        lon, lat, values, areas = (np.concatenate([one, one[:, 30:31]], axis=1) for one in (lon, lat, values, areas))
        lon, lat = lon.copy(), lat.copy()
        lon[25, 40] = lat[25, 40] = np.nan
        record = taken(write(tmp_path / "coast.nc", lon, lat, values))
        there = np.isfinite(values)
        assert record["route"] == mean_method.CENTRES
        assert record["left_out"] == {"copies": there[:, -1].sum(), "no_position": 1}
        there[:, -1] = False
        there[25, 40] = False
        of_the(record, areas, there)
        assert "repeat other cells" in mean_method.facts(record) and f"{there.sum():,} cells" in mean_method.facts(record)

    def test_land_that_is_nan_and_not_declared(self, coast, tmp_path):
        # as eReefs' output is
        lon, lat, values, areas, _ = coast
        path = write(tmp_path / "declared.nc", lon, lat, values)
        with xr.open_dataset(path, decode_times=False) as ds:
            ds.load().to_netcdf(tmp_path / "land.nc", encoding={name: {"_FillValue": None} for name in ("tos", "nav_lon", "nav_lat")})
        record = taken(str(tmp_path / "land.nc"))
        of_the(record, areas, np.isfinite(values))
        assert record["no_values"] == np.isnan(values).sum() and "left_out" not in record

    def test_axes(self, tmp_path):
        lon, lat = np.arange(0, 30.0, 2), np.arange(40, 60.0, 1)
        values = np.add.outer(lat, lon)
        path = str(tmp_path / "axes.nc")
        xr.Dataset(
            {"tos": (("time", "lat", "lon"), np.stack([values, 2 * values]))},
            coords={"lon": ("lon", lon, EAST), "lat": ("lat", lat, NORTH), "time": ("time", [0.0, 1.0], {"units": "days since 2000-01-01"})},
        ).to_netcdf(path)
        record = taken(path)
        assert record["route"] == mean_method.AXES
        areas = np.diff(np.sin(np.radians(edges(lat))))[:, None] * np.radians(np.diff(edges(lon)))[None, :] * 6371000.0**2
        of_the(record, areas, np.isfinite(values))

    def test_cells_that_come_and_go(self, coast, tmp_path):
        lon, lat, values, areas, corners = coast
        path = write(tmp_path / "ice.nc", lon, lat, values, corners)
        with xr.open_dataset(path, decode_times=False) as ds:
            ds = ds.load()
        ds.tos[1, :10] = np.nan
        ds.to_netcdf(tmp_path / "moving.nc")
        record = taken(str(tmp_path / "moving.nc"))
        first, second = np.isfinite(values), np.isfinite(ds.tos.values[1])
        assert record["cells"] == [second.sum(), first.sum()]
        assert record["area_km2"] == pytest.approx([areas[second].sum() / 1e6, areas[first].sum() / 1e6], rel=5e-3)
        assert "at each time" in mean_method.facts(record)

    def test_corners_that_oceanval_worked_out(self, tmp_path):
        """A rotated grid has no corners in its file: extent.place gives it some, from its projection."""
        rlon, rlat = np.arange(-5, 5.1, 0.5), np.arange(-4, 4.1, 0.5)
        path = str(tmp_path / "rotated.nc")
        xr.Dataset(
            {"tos": (("rlat", "rlon"), np.add.outer(rlat, rlon), {"grid_mapping": "crs"}),
             "crs": ((), 0, {"grid_mapping_name": "rotated_latitude_longitude", "grid_north_pole_latitude": 37.5,
                             "grid_north_pole_longitude": 177.5})},
            coords={"rlon": ("rlon", rlon, {"units": "degrees", "standard_name": "grid_longitude"}),
                    "rlat": ("rlat", rlat, {"units": "degrees", "standard_name": "grid_latitude"})},
        ).to_netcdf(path)
        assert extent.corners_made(path, "tos")
        origin = analysis_series.grid_origin({"files": [path], "parts": ["tos"]})
        ds = nc.open_data(path, checks=False)
        extent.place(ds, "tos")
        ds.run()
        record = {**analysis_series.robust_spatial_mean(ds, "tos", 1, facts=True)[1], **origin}
        assert "map projection" in mean_method.statement(record)
        assert mean_method.columns(record)["method"] == mean_method.PROJECTION
        assert not extent.corners_made(write(tmp_path / "x.nc", *(np.add.outer(rlat, rlon) for _ in range(3))), "tos")

    def test_a_mesh_is_not_calculated_and_nv_is_asked_for(self, tmp_path):
        rng = np.random.default_rng(0)
        path = str(tmp_path / "mesh.nc")
        xr.Dataset(
            {"tos": (("time", "node"), rng.random((TIMES, 200)), {"coordinates": "lon lat"})},
            coords={"lon": ("node", rng.uniform(0, 5, 200), EAST), "lat": ("node", rng.uniform(50, 52, 200), NORTH),
                    "time": ("time", [0.0, 1.0], {"units": "days since 2000-01-01"})},
        ).to_netcdf(path)
        ds = nc.open_data(path, checks=False)
        rows, notes, record = analysis_series.region_values(ds, "tos", ds.times, None, None, None, {})
        assert record["route"] == mean_method.NONE and notes == []
        assert "keep nv, lon and lat" in mean_method.text(record)
        assert all(np.isnan(row[-1]) for row in rows)

    def test_a_total_says_the_same(self, coast, tmp_path):
        lon, lat, values, areas, corners = coast
        for name, ends, route in (("a", None, mean_method.CENTRES), ("b", corners, mean_method.CORNERS)):
            found = totals.field_series(nc.open_data(write(tmp_path / f"{name}.nc", lon, lat, values, ends), checks=False), "tos")
            record = found.attrs["mean_method"]
            assert record["route"] == route
            of_the(record, areas, np.isfinite(values))
            assert found.area.iloc[0] / 1e6 == pytest.approx(record["area_km2"][1])


def test_fvcom_cells_with_many_sides_are_kept(tmp_path):
    """The cells of raw FVCOM output are the polygons round its nodes, whose centres are in no rows: their areas are the third
    of each triangle's (Danilov 2013)."""
    import glob

    from simulations import write_fvcom

    write_fvcom(str(tmp_path))
    ds = nc.open_fvcom(sorted(glob.glob(f"{tmp_path}/**/*.nc", recursive=True))[0], variables=["temp"])
    ds.top()
    ds.run()
    values, record = analysis_series.robust_spatial_mean(ds, "temp", len(ds.times), facts=True)
    assert record["route"] == mean_method.MESH and np.isfinite(values).all()


def test_the_record_is_in_the_results_and_on_the_page(coast, tmp_path, monkeypatch):
    import glob

    import pandas as pd

    import oceanval

    monkeypatch.chdir(tmp_path)
    lon, lat, values, areas, _ = coast
    path = write(tmp_path / "one.nc", lon, lat, values)
    with xr.open_dataset(path, decode_times=False) as ds:
        ds = ds.load().isel(time=[0])
    year = tmp_path / "sim" / "2000"
    year.mkdir(parents=True)
    months = xr.concat([ds.assign_coords(time=("time", [30.4 * m + 15], ds.time.attrs)) for m in range(12)], "time")
    months.to_netcdf(year / "sim_1m_20000101_20001231_grid_T.nc", encoding={"tos": {"_FillValue": 1e20}})
    chosen = {"SST": {"start": 2000, "end": 2000, "surface": True}}
    oceanval.analyze(str(tmp_path / "sim"), {"SST": "tos"}, long_term=chosen, seasonal=chosen, n_dirs_down=1, out_dir=str(tmp_path), view=False, cores=1)
    folder = tmp_path / "oceanval_analysis"
    with open(folder / "results" / "analysis.json") as file:
        record = json.load(file)["variables"][0]["long_term"]["layers"]["surface"]["mean_method"]
    of_the(record, areas, np.isfinite(values))
    for name in ("long_term", "seasonal"):
        frame = pd.read_csv(folder / "results" / f"sst_surface_{name}.csv")
        assert set(frame.method) == {mean_method.CENTRES} and set(frame.cells) == {np.isfinite(values).sum()}
    pages = [open(page).read() for page in glob.glob(f"{folder}/**/*.html", recursive=True)]
    words = "positions of the cell centres because"
    assert any(words in page and f"{np.isfinite(values).sum():,} cells covering" in page for page in pages)
    assert any(words in page and "Domain means" in page for page in pages)
