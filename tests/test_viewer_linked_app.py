"""The viewer's linked maps over HTTP (oceanval.viewer_linked): one colour scale, one simulation's units and longitudes,
the value under the pointer, and the difference and its statistics."""

import json

import numpy as np
import pytest
from test_app import get_json, leftover_dir  # noqa: F401 (leftover_dir is autouse)
from test_viewer_app import _view, _wait_for_times, app  # noqa: F401 (app is a fixture)
from test_viewer_compare import grid_file, weighted
from viewer_simulations import nemo_simulation

from oceanval import viewer_cells, viewer_plots
from oceanval.viewer_catalogue import describe_variables


def _open(app, *folders, ndown="0"):
    for number, folder in enumerate(folders, 1):
        _view(app, folder, panel=number, ndown=ndown)
    for number in range(1, len(folders) + 1):
        _wait_for_times(app, panel=number)


def _maps(*numbers, name="sst", **changes):
    return json.dumps([{"viewer": n, "stream": 0, "vars": [name], "step": 0, "level": 0, **changes} for n in numbers])


def _linked(app, maps, **query):
    return get_json(app, "/api/viewer/linked", maps=maps, **query)[1]


def test_one_scale_units_and_longitudes(app, tmp_path):
    # 2 lon + lat, and the same 5 warmer, in kelvin and longitudes of 0 to 360
    one = grid_file(tmp_path / "a", lon=(-180, 180), lat=(-60, 60), step=10, values=lambda x, y: x / 10)
    two = grid_file(
        tmp_path / "b", lon=(0, 360), lat=(-60, 60), step=10, units="K",
        values=lambda x, y: np.where(x > 180, x - 360, x) / 10 + 5 + 273.15,
    )
    _open(app, one, two)
    reply = _linked(app, _maps(1, 2), difference="[2, 1]")
    assert reply["ok"], reply
    assert reply["units"] == "degC" and reply["notes"] == ["b is converted from K to degC."]
    # the joint range, -17.5 to 22.5, symmetric about 0
    assert reply["clim"] == pytest.approx([-22.5, 22.5], abs=1e-3)
    maps = reply["maps"]
    assert maps["1"]["clim"] == maps["2"]["clim"] == reply["clim"]
    assert maps["1"]["item"]["axes"] == "lonlat" and maps["2"]["item"]["aspect"] == pytest.approx(maps["1"]["item"]["aspect"])
    assert reply["difference"]["ok"] and reply["difference"]["clim"] == pytest.approx([-5, 5], abs=1e-3)
    # the same place on every map, west of Greenwich, where the second's own longitude is 285
    drawn = json.dumps({"1": maps["1"]["drawn"], "2": maps["2"]["drawn"], "difference": reply["difference"]["drawn"]})
    found = get_json(app, "/api/viewer/linked/values", x=-75, y=25, drawn=drawn)[1]
    assert found["place"] == "75°W, 25°N"
    assert found["values"] == pytest.approx({"1": -7.5, "2": -2.5, "difference": 5}, abs=1e-3)
    # land, and off the maps
    assert get_json(app, "/api/viewer/linked/values", x=-175, y=-55, drawn=drawn)[1]["values"]["1"] is None
    # a click there finds the cell the file has it in, though the map is kept no longer
    for number in (maps["2"]["drawn"], 10**6):
        clicked = get_json(
            app, "/api/viewer/point", viewer=2, stream=0, vars='["sst"]', step=0, level=0, x=-75, y=25,
            drawn=number, centre=maps["2"]["centre"],
        )[1]
        assert clicked["cell"] == {"lat": 8, "lon": 28} and clicked["mark"] == [-75, 25]
    # an animation's scale, over both steps (the second is 1 more) of both
    scale = get_json(app, "/api/viewer/linked/limits", maps=_maps(1, 2, first=0, last=1))[1]
    assert scale["symmetric"] and scale["vmax"] == pytest.approx(23.5, abs=1e-2)


def test_variables_that_are_not_the_same_have_units_and_a_scale_each(app, tmp_path):
    one = grid_file(tmp_path / "a", lon=(-180, 180), lat=(-60, 60), step=10, values=lambda x, y: x / 10)
    two = grid_file(tmp_path / "b", lon=(0, 360), lat=(-60, 60), step=10, units="K", values=lambda x, y: x / 10 + 280)
    _open(app, one, two)
    maps = json.loads(_maps(1, 2))
    maps[1].update(cmap="magma", log="1")
    reply = _linked(app, json.dumps(maps), same="0", cmap="viridis", vmin="0", vmax="1")
    assert reply["ok"] and "difference" not in reply and reply["notes"] == [] and reply["units"] is None
    first, second = reply["maps"]["1"], reply["maps"]["2"]
    # each of its own values, in its own units; the limits given were not for either
    assert first["clim"] == pytest.approx([-17.5, 17.5], abs=1e-3) and second["clim"][0] > 280
    assert (first["units_said"]["units"], second["units_said"]["units"]) == ("°C", "K")
    # colours are found for the one that has none chosen
    assert first["palettes"] == viewer_plots.palettes() and "palettes" not in second
    assert "LogColorMapper" in json.dumps(second["item"]) and "LogColorMapper" not in json.dumps(first["item"])
    # one place is one place on both
    drawn = json.dumps({"1": first["drawn"], "2": second["drawn"]})
    values = get_json(app, "/api/viewer/linked/values", x=-75, y=25, drawn=drawn)[1]["values"]
    assert values == pytest.approx({"1": -7.5, "2": 28.5 + 280}, abs=1e-3)
    # limits each are kept to, as is an animation's scale
    maps[1].update(vmin="290", vmax="300", log="")
    assert _linked(app, json.dumps(maps), same="0")["maps"]["2"]["clim"] == [290, 300]
    for each in maps:
        each.update(first=0, last=1)
    scale = get_json(app, "/api/viewer/linked/limits", maps=json.dumps(maps), same="0")[1]
    assert scale["ok"] and scale["each"]["1"]["vmax"] == pytest.approx(18.5, abs=1e-2) and scale["each"]["2"]["vmin"] > 270


def test_the_units_can_be_those_of_another_than_the_one_that_leads(app, tmp_path):
    _open(app, grid_file(tmp_path / "a", units="K", values=lambda x, y: x / 10 + 280), grid_file(tmp_path / "b"))
    reply = _linked(app, _maps(1, 2), difference="[1, 2]", units_of=json.dumps({"viewer": 2, "label": "b", "stream": 0, "vars": ["sst"]}))
    assert reply["units"] == "degC" and reply["notes"] == ["a is converted from K to degC."] and reply["difference"]["ok"]
    assert reply["maps"]["1"]["clim"][1] < 100
    gone = _linked(app, _maps(1, 2), units_of=json.dumps({"viewer": 4, "label": "d", "stream": 0, "vars": ["sst"]}))
    assert gone == {"ok": False, "error": "One of the maps is no longer there."}


def test_what_cannot_be_subtracted_is_said(app, tmp_path):
    _open(app, grid_file(tmp_path / "a"), grid_file(tmp_path / "b", units="mmol m-3"))
    reply = _linked(app, _maps(1, 2), difference="[1, 2]")
    # the maps are there all the same
    assert reply["ok"] and reply["maps"]["1"]["ok"] and reply["maps"]["2"]["ok"]
    assert reply["difference"] == {"ok": False, "error": "b is in mmol m-3, which cannot be converted to degC."}
    assert not _linked(app, _maps(1, 3))["ok"]


def test_a_curvilinear_grid_and_the_missing_value(app, tmp_path):
    simulation = nemo_simulation(str(tmp_path / "nemo"), years=(2000,), layout="flat")
    _open(app, simulation, simulation)
    maps = json.dumps([{"viewer": n, "stream": 0, "vars": ["votemper"], "step": step, "level": 0} for n, step in ((1, 0), (2, 1))])
    reply = _linked(app, maps, difference="[2, 1]", vmin="0", vmax="20")
    assert reply["clim"] == [0, 20] and reply["difference"]["note"] == ""
    # a day on, it is 1 more everywhere
    assert reply["difference"]["clim"] == pytest.approx([-1, 1], abs=1e-3)


@pytest.mark.parametrize("lon, centre, expected", [
    # the globe comes apart at the other longitude; part of it is moved whole
    (np.arange(5.0, 360, 10), 0, (-175, 175)),
    (np.arange(-175.0, 180, 10), 180, (5, 355)),
    (np.arange(300.0, 340, 5), -40, (-60, -25)),
    (np.arange(150.0, 215, 5), 0, (150, 210)),
])
def test_longitudes_are_moved_and_the_cells_with_them(lon, centre, expected):
    import xarray as xr

    lat = np.arange(-20.0, 25, 10)
    data = xr.DataArray(
        np.arange(lat.size * lon.size, dtype="float64").reshape(lat.size, lon.size), dims=("lat", "lon"),
        coords={"lat": ("lat", lat, {"units": "degrees_north"}), "lon": ("lon", lon, {"units": "degrees_east"})}, name="v",
    )
    about = describe_variables(data.to_dataset(), None)["v"]
    before = viewer_plots._lay_out(data, about, "v")
    layout = viewer_plots.moved_to(before, centre)
    assert (float(layout.data.lon.min()), float(layout.data.lon.max())) == expected
    assert layout.kind == "image"
    for x in layout.data.lon.values:
        cell = layout.cells.at(x + 1, 11)
        # the cell of the file has the value the map has there
        assert float(data.isel(cell)) == float(layout.data.sel(lat=10, lon=x))
        assert layout.cells.centre(cell) == (x, 10)
    assert isinstance(layout.cells, viewer_cells.MovedCells) == (layout is not before)
