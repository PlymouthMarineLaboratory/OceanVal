"""The units the viewer's maps are shown in (oceanval.viewer_units): OceanVal's conversion, the numbers the user gives, and
the same of them in a map, its colours, a click and its plots, and a difference."""

import json

import numpy as np
import pytest
from test_app import get_json, leftover_dir, post  # noqa: F401 (leftover_dir is autouse)
from test_viewer_app import _panel, _view, _wait_for_times, app  # noqa: F401 (app is a fixture)
from test_viewer_compare import grid_file

from oceanval import viewer_units
from oceanval.viewer_units import PanelUnits, conversion


def about(units, name="v", long_name="", **more):
    return {"name": name, "long_name": long_name, "units": units, **more}


# ---- a conversion ----

@pytest.mark.parametrize("own, wanted, name, expected", [
    ("K", "degC", "sst", (1, -273.15)),
    ("g m-3", "mg m-3", "chl", (1000, 0)),
    ("umol kg-1", "mmol m-3", "no3", (1.025, 0)),
    ("mmol m-3", "mmol/m3", "no3", (1, 0)),
])
def test_oceanval_works_it_out(own, wanted, name, expected):
    found = conversion(about(wanted), about(own, name), "A")
    assert found.possible and (found.multiplier, found.adder) == pytest.approx(expected)
    assert found.units == wanted and bool(found.note) == (expected != (1, 0))


def test_what_cannot_be_converted_stays_as_it_is():
    found = conversion(about("degC"), about("mmol m-3"), "A")
    assert not found.possible and not found.changes and found.units == "mmol m-3"
    assert found.note == "A is in mmol m-3, which cannot be converted to degC."
    assert found.reply(about("mmol m-3"))["doubt"] == found.note


def test_units_that_are_not_known_are_said():
    lacking = conversion(about("degC"), about(""), "A")
    assert lacking.possible and not lacking.changes and lacking.units == "degC" and "do not give its units" in lacking.note
    assert conversion(about(""), about("degC"), "A").status == "unknown"
    # neither has any: there is nothing to say
    assert conversion(about(""), about(""), "A").note == ""


def test_what_is_written_need_not_be_what_is_read():
    # the data store's salinity is written with no units, and read as 1
    stored = about("", "s_an", "Salinity", units_read="1", quantity="salinity")
    found = conversion(about("psu", "vosaline"), stored, "WOA23")
    assert found.status == "same" and found.units == "psu" and found.note == ""
    # and an ice fraction is made a percentage, by which variable it is
    ice = about("", "ice", "Sea-ice concentration", units_read="1", quantity="siconc")
    assert conversion(about("%", "sic"), ice, "OISST").multiplier == 100
    # an oxygen mass is of O2, as the data store's side says
    oxygen = about("µmol kg⁻¹", "o_an", "Oxygen", units_read="micromoles_per_kilogram", quantity="oxygen")
    found = conversion(about("mg/l", "O2_o"), oxygen, "WOA23")
    assert found.multiplier == pytest.approx(1.025 * 31.998 / 1000, rel=1e-3)


def test_the_users_numbers():
    units, one = PanelUnits(), about("mmol m-3", "no3")
    wanted = about("mg m-3")
    assert not units.to(wanted, one, "A").possible
    units.type(wanted, one, "A", {"multiplier": "14", "adder": ""})
    found = units.to(wanted, one, "A")
    assert found.possible and (found.multiplier, found.adder, found.units) == (14, 0, "mg m-3")
    assert found.note == "A is shown as its value × 14, as you set." and not found.reply(one)["doubt"]
    # they are of those units alone
    assert not units.to(about("degC"), one, "A").possible
    units.type(wanted, one, "A", {"multiplier": "", "adder": ""})
    assert not units.to(wanted, one, "A").possible
    for bad in ({"multiplier": "0"}, {"multiplier": "x"}, {"adder": "nan"}):
        with pytest.raises(ValueError, match="not 0"):
            units.type(wanted, one, "A", bad)


def test_what_oceanval_would_do_is_not_the_users():
    units, one, wanted = PanelUnits(), about("K", "sst"), about("degC")
    units.type(wanted, one, "A", {"multiplier": "1", "adder": "-273.15"})
    assert not units.typed
    # no conversion at all is
    units.type(wanted, one, "A", {"multiplier": "", "adder": ""})
    assert units.to(wanted, one, "A").status == "typed" and not units.to(wanted, one, "A").changes


def test_choosing_units():
    units, one = PanelUnits(), about("K", "sst")
    assert units.alone(one, "A").units == "K"
    units.choose(one, " degC ")
    assert units.alone(one, "A").adder == -273.15
    for same in ("", "K"):
        units.choose(one, "degC")
        units.choose(one, same)
        assert not units.chosen
    with pytest.raises(ValueError, match="too long"):
        units.choose(one, "m" * (viewer_units.UNITS_MOST + 1))


@pytest.mark.parametrize("numbers, span, expected", [
    ((2, 0), (-1, 4, 0.5), (-2, 8, 1)), ((-1, 0), (1, 4, 1), (-4, -1, None)), ((1, 10), (-1, 4, 0.5), (9, 14, 9)),
    ((1, -2), (-1, 4, 0.5), (-3, 2, None)), ((1, 0), (1, 2, 1), (1, 2, 1)),
])
def test_the_reach_of_a_plot(numbers, span, expected):
    assert viewer_units.Conversion(*numbers).reach(span) == expected


# ---- over HTTP ----

def _open(app, *folders):
    for number, folder in enumerate(folders, 1):
        _view(app, folder, panel=number, ndown="0")
    for number in range(1, len(folders) + 1):
        _wait_for_times(app, panel=number)


def _maps(*numbers, **more):
    return [{"viewer": n, "stream": 0, "vars": ["sst"], "step": 0, "level": 0, **more} for n in numbers]


def _set(app, *numbers, units="", boxes=None, **more):
    return post(app, "/api/viewer/units", {"maps": _maps(*numbers), "units": units, "conversions": boxes or {}, **more})


def _rows(app, *numbers, **more):
    return get_json(app, "/api/viewer/units", maps=json.dumps(_maps(*numbers)), **more)[1]["rows"]


AT = {"viewer": 1, "stream": 0, "vars": '["sst"]', "step": 0, "level": 0}


def test_a_panels_units_are_those_of_all_it_shows(app, tmp_path):
    # 2 lon + lat + 300, in kelvin
    _open(app, grid_file(tmp_path / "a", units="K", values=lambda x, y: 2 * x + y + 300))
    before = get_json(app, "/api/viewer/plot", **AT)[1]
    assert before["units_said"] == {"units": "K", "own": "K", "changed": False, "typed": False, "doubt": ""}
    number = _panel(app, 1)["units_number"]
    assert _set(app, 1, units="degC") == (200, {"ok": True})
    assert _panel(app, 1)["units_number"] == number + 1
    after = get_json(app, "/api/viewer/plot", **AT)[1]
    assert after["units_said"]["units"] == "°C" and after["units_said"]["changed"]
    assert after["clim"] != before["clim"]
    limits = [get_json(app, "/api/viewer/limits", **AT)[1] for _ in range(1)][0]
    # the lowest and highest there are: 2 x -19.5 + 42.5 (the south-west corner is missing), and 2 x 9.5 + 59.5, and 1 more
    assert [limits["vmin"], limits["vmax"]] == pytest.approx(
        np.array(after["clim"]) + [0, 1], abs=1.5
    )
    clicked = get_json(app, "/api/viewer/point", x=0.5, y=50.5, drawn=after["drawn"], **AT)[1]
    assert clicked["units"] == "degC"
    kind = clicked["plots"][0]["kind"] if clicked["plots"] else "series"
    shown = None
    for _ in range(100):
        shown = get_json(app, "/api/viewer/point/plot", cell=json.dumps(clicked["cell"]), kind=kind, page="p", **AT)[1]
        if shown["complete"]:
            break
    text = json.dumps(shown["item"])
    assert "degC" in text
    # in the units of the files again
    assert _set(app, 1, reset=True) == (200, {"ok": True})
    assert get_json(app, "/api/viewer/plot", **AT)[1]["clim"] == before["clim"]


def test_the_pop_outs_rows(app, tmp_path):
    _open(app, grid_file(tmp_path / "a"), grid_file(tmp_path / "b", units="K"), grid_file(tmp_path / "c", units="mmol m-3"))
    lead, two, three = _rows(app, 1, 2, 3)
    assert (lead["own"], lead["units"], lead["check"]["status"]) == ("degC", "degC", "same")
    assert (two["viewer"], two["label"], two["own"], two["units"], two["check"]["adder"]) == (2, "b", "K", "degC", -273.15)
    assert three["check"]["status"] == "unknown" and three["multiplier"] is None
    # units that are only being typed change nothing
    lead, two, _ = _rows(app, 1, 2, 3, units="K")
    assert lead["check"]["adder"] == 273.15 and two["check"]["status"] == "same"
    assert _rows(app, 1)[0]["units"] == "degC"


def test_linked_maps_are_in_the_units_of_the_first(app, tmp_path):
    _open(app, grid_file(tmp_path / "a", values=lambda x, y: 0 * x + 10), grid_file(tmp_path / "b", units="K", values=lambda x, y: 0 * x + 280.15))

    def linked(**query):
        return get_json(app, "/api/viewer/linked", maps=json.dumps(_maps(1, 2)), difference="[1, 2]", **query)[1]

    def values(reply):
        drawn = json.dumps({"1": reply["maps"]["1"]["drawn"], "2": reply["maps"]["2"]["drawn"], "difference": reply["difference"]["drawn"]})
        return get_json(app, "/api/viewer/linked/values", x=0.5, y=50.5, drawn=drawn)[1]["values"]

    reply = linked()
    assert reply["units"] == "degC" and reply["maps"]["2"]["units_said"]["own"] == "K"
    assert values(reply) == pytest.approx({"1": 10, "2": 7, "difference": 3}, abs=1e-3)
    # the first in kelvin: so are they all
    assert _set(app, 1, 2, units="K")[0] == 200
    reply = linked()
    assert reply["units"] == reply["difference"]["units"] == "K"
    assert values(reply) == pytest.approx({"1": 283.15, "2": 280.15, "difference": 3}, abs=1e-3)
    # the second by the user's own numbers
    assert _set(app, 1, 2, units="K", boxes={"1": {"multiplier": "1", "adder": "273.15"}, "2": {"multiplier": "2", "adder": "1"}})[0] == 200
    reply = linked()
    assert values(reply) == pytest.approx({"1": 283.15, "2": 561.3, "difference": -278.15}, abs=1e-3)
    assert "b is shown as its value × 2 + 1, as you set." in reply["notes"]
    row = _rows(app, 1, 2)[1]
    assert (row["multiplier"], row["adder"]) == (2, 1)
    limits = get_json(app, "/api/viewer/linked/limits", maps=json.dumps(_maps(1, 2, first=0, last=1)))[1]
    assert limits["vmin"] == pytest.approx(283.15, abs=0.1) and limits["vmax"] == pytest.approx(563.3, abs=0.1)


def test_numbers_make_a_difference_possible(app, tmp_path):
    _open(app, grid_file(tmp_path / "a", values=lambda x, y: 0 * x + 10), grid_file(tmp_path / "b", units="mmol m-3", values=lambda x, y: 0 * x + 4))
    ask = {"maps": json.dumps(_maps(1, 2)), "difference": "[1, 2]"}
    assert not get_json(app, "/api/viewer/linked", **ask)[1]["difference"]["ok"]
    assert _set(app, 1, 2, units="degC", boxes={"2": {"multiplier": "2"}})[0] == 200
    reply = get_json(app, "/api/viewer/linked", **ask)[1]
    assert reply["difference"]["ok"] and reply["difference"]["clim"] == pytest.approx([-2, 2])


def test_numbers_that_cannot_be_used_change_nothing(app, tmp_path):
    _open(app, grid_file(tmp_path / "a"), grid_file(tmp_path / "b", units="K"))
    status, reply = _set(app, 1, 2, units="K", boxes={"1": {"multiplier": "0"}, "2": {"adder": "x"}})
    assert status == 400 and set(reply["errors"]) == {"1", "2"}
    assert _rows(app, 1)[0]["units"] == "degC"
    assert _set(app, 3)[0] == 400 and not _set(app, 3)[1]["ok"]


def test_another_simulation_starts_with_its_own_units(app, tmp_path):
    _open(app, grid_file(tmp_path / "a", units="K"))
    _set(app, 1, units="degC")
    _open(app, grid_file(tmp_path / "b", units="K"))
    assert _rows(app, 1)[0]["units"] == "K"
