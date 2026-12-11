"""The credible bounds of the simulation monitor (oceanval.monitor_bounds):
their sources, the model variables recognised, and their units. Nothing is
read: the names and units are those of the simulations they were drawn up from."""

import math
import re

import pytest

from oceanval import monitor_bounds as mb
from oceanval import sim_monitor


class TestTheBounds:
    @pytest.mark.parametrize("quantity", sorted(mb.QUANTITIES))
    def test_each_has_a_range_units_and_sources(self, quantity):
        found = mb.QUANTITIES[quantity]

        assert math.isfinite(found["low"]) and math.isfinite(found["high"])
        assert found["low"] < found["high"]
        assert isinstance(found["units"], str)
        assert found["sources"] and found["how"].strip()
        for source in found["sources"]:
            assert source in mb.REFERENCES and source in mb.SHORT

    def test_every_name_recognised_has_bounds(self):
        assert set(mb.NAMES.values()) <= set(mb.QUANTITIES)
        assert set(mb.PARTS.values()) <= set(mb.QUANTITIES)

    def test_every_preset_with_bounds_is_a_quantity(self):
        for name in ("Temperature", "Salinity", "Nitrate", "Dissolved organic carbon", "Surface ocean pCO2"):
            assert sim_monitor.preset_of(name) in mb.QUANTITIES


class TestTheVariablesRecognised:
    """By the model variable, whatever the user calls it: the state variables
    of NEMO-ERSEM (COMFORT AMM7), FVCOM-ERSEM and MEDUSA (eORCA1) output"""

    @pytest.mark.parametrize("model_variable, quantity", [
        ("N1_p", "phosphate"), ("N3_n", "nitrate"), ("N4_n", "ammonium"), ("N5_s", "silicate"),
        ("O2_o", "oxygen"), ("O2_AOU", "aou"), ("O2_eO2mO2", "o2sat"),
        ("O3_c", "dic"), ("O3_TA", "alkalinity"), ("O3_pH", "ph"), ("O3_pCO2", "pco2"), ("O3_fair", "co2flux"),
        ("O3_Om_cal", "omegacalcite"), ("O3_Om_arg", "omegaaragonite"),
        ("P1_c", "diatoms"), ("P2_c", "nanophytoplankton"), ("P3_c", "picophytoplankton"), ("P4_c", "microphytoplankton"),
        ("B1_c", "bacteria"), ("Z4_c", "mesozooplankton"), ("Z5_c", "microzooplankton"),
        ("light_xEPS", "kd490"),
        ("DIN", "nitrate"), ("SIL", "silicate"), ("FER", "iron"), ("OXY", "oxygen"), ("DiC", "dic"), ("ALK", "alkalinity"),
        ("votemper", "temperature"), ("thetao", "temperature"), ("vosaline", "salinity"), ("zos", "ssh"),
    ])
    def test_a_model_variable_alone(self, model_variable, quantity):
        assert mb.quantity_of(None, model_variable) == quantity

    def test_the_preset_comes_first(self):
        assert mb.quantity_of("temperature", "some_name") == "temperature"

    @pytest.mark.parametrize("model_variable, quantity", [
        ("P1_Chl+P2_Chl+P3_Chl+P4_Chl", "chlorophyll"),
        ("CHD+CHN", "chlorophyll"),
        ("R1_c+R2_c+R3_c", "doc"),
        ("R4_c+R6_c+R8_c", "poc"),
        ("Y2_c+Y3_c", "macrobenthos"),
    ])
    def test_a_sum_of_parts_of_one_quantity_has_the_total_bounds(self, model_variable, quantity):
        assert mb.quantity_of(None, model_variable) == quantity

    @pytest.mark.parametrize("model_variable", [
        "N3_n+N4_n",  # two quantities
        "N3_n*2",  # a formula
        "P1_n",  # nitrogen of diatoms: no source
        "P1_fP1O3c",  # a rate
        "no_such_variable",
    ])
    def test_others_have_none(self, model_variable):
        assert mb.quantity_of(None, model_variable) is None
        assert mb.bounds_for(None, model_variable, "mmol/m^3") is None


class TestTheUnits:
    @pytest.mark.parametrize("model_variable, units, low, high", [
        ("O3_TA", "umol/kg", 1551.0, 2732.0),
        ("O3_TA", "mmol/m^3", 1590.0, 2800.0),  # x 1.025 kg/l
        ("O3_pCO2", "1e-6", 139.0, 624.0),  # a millionth of an atmosphere
        ("O2_eO2mO2", "%", 0.0, 176.0),
        ("O2_eO2mO2", "1", 0.0, 1.76),
        ("FER", "mmol-Fe/m3", 0.0, 0.00839),  # nmol/l
        ("thetao", "K", 270.6, 313.1),
        ("O3_fair", "mmol C/m^2/d", -16.7, 16.7),  # mol/m2/yr
        ("P1_c", "mmol C/m^3", 0.0, 345.9),  # mg C/m3 by 12.011 g/mol
        ("siconc", "%", 0.0, 100.0),
        ("zos", "cm", -800.0, 800.0),
    ])
    def test_converted_into_the_models(self, model_variable, units, low, high):
        found = mb.bounds_for(None, model_variable, units)

        assert (found["low"], found["high"]) == (pytest.approx(low), pytest.approx(high))
        assert found["units"] == units and found["origin"] == "literature"
        assert found["conversion"]

    def test_a_sum_is_converted_as_its_total(self):
        found = mb.bounds_for("doc", "R1_c+R2_c+R3_c", "mg C/m^3")

        assert (found["low"], found["high"]) == (0.0, 6820.0)
        assert "12.011" in found["conversion"]

    def test_units_it_cannot_convert_give_no_bounds(self):
        found = mb.bounds_for(None, "N3_n", "furlongs")

        assert found["quantity"] == "nitrate"
        assert mb.usable(found) is None
        assert "cannot convert" in found["conversion"]

    def test_rounded_to_four_figures(self):
        assert (mb.rounded(313.16), mb.rounded(0.0083914), mb.rounded(0)) == (313.2, 0.008391, 0.0)


class TestTheUsersOwn:
    def test_given_and_none(self):
        checked = mb.check_given({"Temperature": (-2, 30), "Nitrate": None}, {"Temperature", "Nitrate"})

        assert checked == {"Temperature": (-2.0, 30.0), "Nitrate": None}
        assert mb.usable(mb.own(-2, 30, "degC")) == (-2.0, 30.0)
        assert mb.usable(mb.off("degC")) is None

    @pytest.mark.parametrize("given, said", [
        ([("Temperature", (0, 1))], "bounds must be"),
        ({"Wind": (0, 1)}, "not in variables"),
        ({"Temperature": (0, 1, 2)}, "(lowest, highest)"),
        ({"Temperature": "0, 1"}, "(lowest, highest)"),
        ({"Temperature": ("cold", 1)}, "numbers"),
        ({"Temperature": (0, math.inf)}, "finite"),
        ({"Temperature": (5, 5)}, "below its highest"),
    ])
    def test_what_is_wrong_is_said(self, given, said):
        with pytest.raises(ValueError, match=re.escape(said)):
            mb.check_given(given, {"Temperature"})


def test_the_references_in_order_of_first_use():
    one = mb.bounds_for(None, "O3_TA", "umol/kg")
    two = mb.bounds_for(None, "N3_n", "mmol/m^3")

    keys = [key for key, _ in mb.references_of([one, None, two, mb.own(0, 1, "")])]
    assert keys[: len(one["sources"])] == one["sources"]
    assert len(keys) == len(set(keys)) == len(set(one["sources"]) | set(two["sources"]))
