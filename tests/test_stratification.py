"""The stratification measures of casts (oceanval.stratification), checked
against values worked out by hand: a two-layer cast's dt, the potential energy
anomaly of a linear density profile (g H drho / 12), EOS-80 density, and the
mixed layer depth's crossing of its density threshold (GLORYS12's rule)."""

import numpy as np
import pandas as pd
import pytest

from oceanval import stratification as st


def _eos80_sigma_t(temperature, salinity):
    """EOS-80's density at one atmosphere (UNESCO 1981, Millero and Poisson),
    less 1000: written out here so the density is checked against something
    other than gsw."""
    t, s = temperature, salinity
    rho_w = (
        999.842594 + 6.793952e-2 * t - 9.095290e-3 * t**2 + 1.001685e-4 * t**3
        - 1.120083e-6 * t**4 + 6.536332e-9 * t**5
    )
    a = 8.24493e-1 - 4.0899e-3 * t + 7.6438e-5 * t**2 - 8.2467e-7 * t**3 + 5.3875e-9 * t**4
    b = -5.72466e-3 + 1.0227e-4 * t - 1.6546e-6 * t**2
    c = 4.8314e-4
    return rho_w + a * s + b * s**1.5 + c * s**2 - 1000


@pytest.mark.parametrize("temperature, salinity", [(5.0, 35.0), (12.0, 34.5), (18.0, 35.5), (10.0, 30.0)])
def test_density_is_eos80_potential_density(temperature, salinity):
    # TEOS-10 and EOS-80 potential densities differ by less than 0.02 kg m-3 in
    # these waters (McDougall and Barker, 2011)
    rho = st.density([temperature], salinity, [50.0], -5.0, 50.0)[0]
    assert rho - 1000 == pytest.approx(_eos80_sigma_t(temperature, salinity), abs=0.02)


def test_pea_of_linear_density_is_g_h_drho_over_12():
    # rho = rho0 + drho d / H, so the mean is rho0 + drho / 2 and
    # phi = g / H * integral (drho (d / H - 1 / 2)) d dd = g drho H / 12
    water_depth, drho = 80.0, 1.5
    depths = np.linspace(0.0, water_depth, 9)
    rho = 1025.0 + drho * depths / water_depth
    assert st.pea_from_density(depths, rho, water_depth) == pytest.approx(st.G * drho * water_depth / 12)


def test_pea_of_a_mixed_column_is_zero():
    assert st.pea_from_density([2.0, 40.0, 78.0], [1026.0, 1026.0, 1026.0], 80.0) == pytest.approx(0.0, abs=1e-9)


def test_pea_of_two_layers():
    # light water of rho1 over the top half, rho2 below, as samples at the centres
    # of the top and bottom cells, with the density linear between them
    water_depth, rho1, rho2 = 100.0, 1025.0, 1026.0
    depths = np.array([0.5, 49.9, 50.1, 99.5])
    rho = np.array([rho1, rho1, rho2, rho2])
    expected_layers = st.G * (rho2 - rho1) * water_depth / 8
    # the jump between 49.9 and 50.1 m is linear, which makes no visible difference
    assert st.pea_from_density(depths, rho, water_depth) == pytest.approx(expected_layers, rel=1e-3)


def _cast(depths, temperature, salinity=None, **extra):
    frame = pd.DataFrame({"lon": -5.0, "lat": 50.0, "year": 2012, "month": 7, "day": 15,
                          "depth": depths, "observation": temperature, "model": temperature})
    if salinity is not None:
        frame = frame.assign(salinity=salinity, model_salinity=salinity)
    return frame.assign(**extra)


def _info(surface, bottom, water, t_surface, t_bottom, s_surface=np.nan, s_bottom=np.nan, **extra):
    row = {"lon": -5.0, "lat": 50.0, "year": 2012, "month": 7, "day": 15,
           "surface_depth": surface, "bottom_depth": bottom, "water_depth": water,
           "model_surface": t_surface, "model_bottom": t_bottom,
           "model_surface_salinity": s_surface, "model_bottom_salinity": s_bottom}
    row.update(extra)
    return pd.DataFrame([row])


def test_dt_is_surface_minus_bottom_at_the_model_cell_centres():
    # a thermocline at 20-30 m; the model's top and bottom cell centres are at
    # 1 m and 79 m of an 80 m water column
    depths = np.array([0.0, 10.0, 20.0, 30.0, 50.0, 78.0])
    temperature = np.array([15.0, 15.0, 15.0, 10.0, 10.0, 10.0])
    table = st.measures(_cast(depths, temperature), _info(1.0, 79.0, 80.0, 15.0, 10.0))
    dt = table.query("measure == 'dt'")
    assert dt.observation.iloc[0] == pytest.approx(5.0)
    assert dt.model.iloc[0] == pytest.approx(5.0)
    assert dt.water_depth.iloc[0] == 80.0
    assert dt.n_samples.iloc[0] == 6


def test_observed_cast_is_interpolated_to_the_surface_and_bottom():
    # samples at 0, 4 and 60 m: the surface (2 m) is between the first two, and
    # the bottom (64 m) is 4 m below the last, within the tolerance
    depths = np.array([0.0, 4.0, 60.0])
    temperature = np.array([16.0, 14.0, 10.0])
    table = st.measures(_cast(depths, temperature), _info(2.0, 64.0, 66.0, 15.0, 10.0))
    dt = table.query("measure == 'dt'").observation.iloc[0]
    assert dt == pytest.approx(15.0 - 10.0)


def test_cast_short_of_the_bottom_has_no_dt():
    # its deepest sample is 30 m above a bottom of 100 m (tolerance 10 m)
    depths = np.array([0.0, 20.0, 70.0])
    temperature = np.array([15.0, 12.0, 10.0])
    table = st.measures(_cast(depths, temperature), _info(1.0, 100.0, 102.0, 15.0, 10.0))
    assert "dt" not in set(table.measure)


def test_cast_with_too_few_samples_or_no_surface_sample_is_left_out():
    few = st.measures(_cast(np.array([0.0, 40.0]), np.array([15.0, 10.0])), _info(1.0, 39.0, 40.0, 15.0, 10.0))
    assert len(few) == 0
    deep = st.measures(
        _cast(np.array([12.0, 20.0, 40.0]), np.array([15.0, 12.0, 10.0])), _info(1.0, 39.0, 40.0, 15.0, 10.0)
    )
    assert len(deep) == 0


def _eos80_mld(t_of, s_of, reference, low=10.0, high=100.0, step=0.01):
    """The depth in (low, high) at which the EOS-80 density of the profile
    t_of(depth), s_of(depth), rising with depth, is first step above that at
    the reference depth, by bisection."""
    top = _eos80_sigma_t(t_of(reference), s_of(reference))
    rise = lambda z: _eos80_sigma_t(t_of(z), s_of(z)) - top - step
    assert rise(low) < 0 < rise(high)
    for _ in range(100):
        middle = (low + high) / 2
        low, high = (middle, high) if rise(middle) < 0 else (low, middle)
    return (low + high) / 2


def test_mld_is_where_the_density_is_0_01_above_the_surfaces():
    # 14 degrees down to 20 m, then 0.1 degrees colder each metre: the density
    # passes 0.01 kg m-3 above the surface's about half a metre below 20 m
    depths = np.concatenate([[0.0, 5.0, 10.0], np.arange(20.0, 41.0)])
    t_of = lambda z: 14.0 - 0.1 * np.clip(z - 20.0, 0.0, None)
    s_of = lambda z: 35.0 + 0.0 * z
    out = st.profile_measures(depths, t_of(depths), s_of(depths), 1.0, 39.5, 40.0, -5.0, 50.0)
    expected = _eos80_mld(t_of, s_of, 1.0, low=20.0, high=21.0)
    assert out["mld"] == pytest.approx(expected, abs=0.02)


def test_mld_of_a_halocline():
    # 12 degrees all the way down, the salinity rising 0.1 a metre below 20 m:
    # a temperature criterion would find no mixed layer at all
    depths = np.concatenate([[0.0, 5.0, 10.0], np.arange(20.0, 41.0)])
    t_of = lambda z: 12.0 + 0.0 * z
    s_of = lambda z: 34.0 + 0.1 * np.clip(z - 20.0, 0.0, None)
    out = st.profile_measures(depths, t_of(depths), s_of(depths), 1.0, 39.5, 40.0, -5.0, 50.0)
    expected = _eos80_mld(t_of, s_of, 1.0, low=20.0, high=21.0)
    assert out["mld"] == pytest.approx(expected, abs=0.02)


def test_mld_is_measured_from_the_surface_not_from_10_m():
    # the salinity rises slowly from the top: 0.01 kg m-3 above the surface's
    # is reached near 20 m, whereas 0.01 above the density at 10 m would be
    # nearer 30 m (the rule of GLORYS12's files, not of its manual)
    depths = np.arange(0.0, 60.0, 2.5)
    t_of = lambda z: 12.0 + 0.0 * z
    s_of = lambda z: 35.0 + 6.8e-4 * z
    out = st.profile_measures(depths, t_of(depths), s_of(depths), 1.0, 59.0, 60.0, -5.0, 50.0)
    expected = _eos80_mld(t_of, s_of, 1.0)
    from_10_m = _eos80_mld(t_of, s_of, 10.0, low=11.0)
    assert 17.0 < expected < 23.0 and from_10_m > expected + 7.0
    assert out["mld"] == pytest.approx(expected, abs=0.05)


def test_mld_is_never_less_than_10_m():
    # a warm layer at the top: the density is far above the surface's at 6 m
    depths = np.array([0.0, 2.0, 4.0, 6.0, 8.0, 12.0, 20.0, 40.0, 59.0])
    temperature = np.array([18.0, 18.0, 18.0, 14.0, 14.0, 14.0, 14.0, 14.0, 14.0])
    out = st.profile_measures(depths, temperature, np.full(9, 35.0), 1.0, 59.0, 60.0, -5.0, 50.0)
    assert out["mld"] == pytest.approx(10.0)


def test_mld_counts_only_a_rise_in_density():
    # warmer, so lighter, all the way down: no rise in density, so the column
    # is mixed to the bed
    depths = np.array([0.0, 5.0, 10.0, 20.0, 30.0, 40.0, 59.0])
    temperature = np.array([12.0, 12.0, 12.0, 12.5, 13.0, 13.5, 14.0])
    out = st.profile_measures(depths, temperature, np.full(7, 35.0), 1.0, 59.0, 60.0, -5.0, 50.0)
    assert out["mld"] == pytest.approx(60.0)


def test_mld_of_a_column_mixed_to_the_bed_is_the_water_depth():
    depths = np.array([0.0, 10.0, 30.0, 59.0])
    out = st.profile_measures(depths, np.full(4, 11.0), np.full(4, 35.0), 1.0, 59.0, 60.0, -5.0, 50.0)
    assert out["mld"] == pytest.approx(60.0)
    assert out["dt"] == pytest.approx(0.0)
    assert out["pea_t"] == pytest.approx(0.0, abs=1e-6)


def test_mld_of_a_cast_short_of_the_bed_that_never_crosses_is_not_known():
    depths = np.array([0.0, 10.0, 20.0, 30.0])
    out = st.profile_measures(depths, np.full(4, 11.0), np.full(4, 35.0), 1.0, 59.0, 60.0, -5.0, 50.0)
    assert np.isnan(out["mld"])


def test_the_definitions_of_the_mld_and_the_default():
    assert set(st.MLD_DEFINITIONS) == {"glorys12", "temperature", "density_0.03"}
    assert st.mld_definition(None) == st.DEFAULT_MLD == "glorys12"
    assert st.mld_definition("density_0.03") == "density_0.03"
    with pytest.raises(ValueError, match="mld must be one of"):
        st.mld_definition("somxl010")
    # only the temperature needs no salinity
    assert [k for k, v in st.MLD_DEFINITIONS.items() if not v["salinity"]] == ["temperature"]


def test_each_definition_of_the_mld_has_a_label_and_a_reference():
    for key, definition in st.MLD_DEFINITIONS.items():
        assert definition["label"] and definition["text"], key
        assert isinstance(definition["about"], str), key
        assert definition["reference"]["text"], key
        assert definition["reference"]["url"].startswith("https://"), key
    # the window's labels say what is measured, not whose it is
    assert st.MLD_DEFINITIONS["glorys12"]["label"] == "Density: 0.01 kg m⁻³ above the surface"
    assert not any("GLORYS12" in v["label"] for v in st.MLD_DEFINITIONS.values())
    # each comes from its own source: GLORYS12's paper, and de Boyer Montégut et al. (2004) for the 0.2 °C and the 0.03
    urls = {k: v["reference"]["url"] for k, v in st.MLD_DEFINITIONS.items()}
    assert urls["glorys12"] == "https://doi.org/10.3389/feart.2021.698876"
    assert urls["temperature"] == urls["density_0.03"] == "https://doi.org/10.1029/2004JC002378"


def test_temperature_mld_is_where_the_temperature_leaves_its_10_m_value_by_0_2():
    # OceanVal's first definition: 14 degrees down to 20 m, then 0.1 degrees
    # colder each metre, 0.2 colder at 22 m; it needs no salinity
    depths = np.array([0.0, 5.0, 10.0, 20.0, 21.0, 22.0, 23.0, 40.0])
    temperature = np.array([14.0, 14.0, 14.0, 14.0, 13.9, 13.8, 13.7, 12.0])
    out = st.profile_measures(depths, temperature, None, 1.0, 39.5, 40.0, -5.0, 50.0, "temperature")
    assert out["mld"] == pytest.approx(22.0, abs=1e-6)
    # warmer counts as much as colder
    out = st.profile_measures(depths, 28.0 - temperature, None, 1.0, 39.5, 40.0, -5.0, 50.0, "temperature")
    assert out["mld"] == pytest.approx(22.0, abs=1e-6)


def test_density_0_03_mld_from_10_m_of_a_halocline():
    # 12 degrees all the way down, the salinity rising 0.1 a metre below 20 m
    depths = np.concatenate([[0.0, 5.0, 10.0], np.arange(20.0, 41.0)])
    t_of = lambda z: 12.0 + 0.0 * z
    s_of = lambda z: 34.0 + 0.1 * np.clip(z - 20.0, 0.0, None)
    out = st.profile_measures(depths, t_of(depths), s_of(depths), 1.0, 39.5, 40.0, -5.0, 50.0, "density_0.03")
    # 0.03 kg m-3 above that at 10 m
    expected = _eos80_mld(t_of, s_of, 10.0, low=20.0, high=21.0, step=0.03)
    assert out["mld"] == pytest.approx(expected, abs=0.02)


def test_the_three_definitions_differ_where_the_density_rises_slowly_from_the_top():
    # the salinity rising 6.8e-4 a metre from the top of a 150 m column: 0.01
    # kg m-3 above the surface's near 20 m; measured from 10 m, 0.03 kg m-3
    # near 67 m; one temperature, so mixed to the bed by the temperature
    depths = np.arange(0.0, 150.0, 2.5)
    t_of = lambda z: 12.0 + 0.0 * z
    s_of = lambda z: 35.0 + 6.8e-4 * z
    found = {
        mld: st.profile_measures(depths, t_of(depths), s_of(depths), 1.0, 149.0, 150.0, -5.0, 50.0, mld)["mld"]
        for mld in st.MLD_DEFINITIONS
    }
    assert found["glorys12"] == pytest.approx(_eos80_mld(t_of, s_of, 1.0), abs=0.05)
    assert found["density_0.03"] == pytest.approx(_eos80_mld(t_of, s_of, 10.0, low=11.0, step=0.03), abs=0.05)
    assert found["temperature"] == pytest.approx(150.0)
    assert found["glorys12"] < found["density_0.03"] < found["temperature"]


def test_without_salinity_only_the_temperature_mld_is_worked_out():
    depths = np.array([0.0, 10.0, 20.0, 21.0, 22.0, 23.0, 40.0])
    temperature = np.array([14.0, 14.0, 14.0, 13.9, 13.8, 13.7, 12.0])
    for mld in st.MLD_DEFINITIONS:
        table = st.measures(_cast(depths, temperature), _info(1.0, 39.5, 40.0, 14.0, 12.0), mld)
        assert ("mld" in set(table.measure)) == (mld == "temperature")


def test_no_salinity_no_mld():
    depths = np.array([0.0, 10.0, 20.0, 21.0, 22.0, 23.0, 40.0])
    temperature = np.array([14.0, 14.0, 14.0, 13.9, 13.8, 13.7, 12.0])
    out = st.profile_measures(depths, temperature, None, 1.0, 39.5, 40.0, -5.0, 50.0)
    assert np.isnan(out["mld"])
    assert np.isfinite(out["dt"]) and np.isfinite(out["pea_t"])
    table = st.measures(_cast(depths, temperature), _info(1.0, 39.5, 40.0, 14.0, 12.0))
    assert set(table.measure) == {"dt", "pea_t"}
    salted = _cast(depths, temperature, np.full(len(depths), 35.0))
    unsalted = _cast(depths, temperature, np.full(len(depths), np.nan)).assign(day=16)
    assert st.casts_without_salinity(_cast(depths, temperature)) == 1
    assert st.casts_without_salinity(pd.concat([salted, unsalted])) == 1
    assert st.casts_without_salinity(salted) == 0


def test_the_model_mld_is_of_the_casts_depths_not_its_bottom_cell():
    # mixed to the bed at the cast's depths; the model's bottom cell centre (59
    # m, 4 m below the deepest sample) is colder, which would cross the threshold
    depths = np.array([0.0, 10.0, 20.0, 40.0, 55.0])
    cast = _cast(depths, np.full(5, 12.0), np.full(5, 35.0))
    table = st.measures(cast, _info(1.0, 59.0, 60.0, 12.0, 8.0, 35.0, 35.0))
    mld = table.query("measure == 'mld'").iloc[0]
    assert mld.observation == pytest.approx(60.0)
    assert mld.model == pytest.approx(60.0)
    # the model's bottom cell is still its bottom for dt
    assert table.query("measure == 'dt'").model.iloc[0] == pytest.approx(4.0)


def test_the_model_mld_leaves_out_the_depths_the_cast_has_no_salinity_at():
    # the model is cold at 20 m, where the cast has no salinity: the model's
    # mixed layer depth is of the other depths, as the cast's is
    depths = np.array([0.0, 10.0, 20.0, 30.0, 55.0])
    cast = _cast(depths, np.full(5, 12.0), np.array([35.0, 35.0, np.nan, 35.0, 35.0]))
    cast = cast.assign(model=[12.0, 12.0, 10.0, 12.0, 12.0], model_salinity=35.0)
    table = st.measures(cast, _info(1.0, 59.0, 60.0, 12.0, 12.0, 35.0, 35.0))
    mld = table.query("measure == 'mld'").iloc[0]
    assert mld.observation == pytest.approx(60.0)
    assert mld.model == pytest.approx(60.0)


def test_thermal_pea_matches_the_linear_case_with_fixed_salinity():
    # temperature linear in depth makes the density nearly linear, so the
    # anomaly is close to g H drho / 12 with drho from the end densities
    depths = np.linspace(0.5, 59.5, 60)
    temperature = 16.0 - 6.0 * depths / 60.0
    out = st.profile_measures(depths, temperature, None, 0.5, 59.5, 60.0, -5.0, 50.0)
    ends = st.density([16.0, 10.0], st.FIXED_SALINITY, [0.0, 60.0], -5.0, 50.0)
    assert out["pea_t"] == pytest.approx(st.G * (ends[1] - ends[0]) * 60.0 / 12, rel=0.03)
    assert np.isnan(out["pea"])


def test_full_pea_uses_salinity_when_it_is_there():
    # fresher on top makes the full anomaly larger than the thermal one
    depths = np.array([0.5, 10.0, 20.0, 30.0, 39.5])
    temperature = np.array([14.0, 14.0, 12.0, 11.0, 11.0])
    salinity = np.array([34.0, 34.2, 35.0, 35.2, 35.2])
    out = st.profile_measures(depths, temperature, salinity, 0.5, 39.5, 40.0, -5.0, 50.0)
    assert out["pea"] > out["pea_t"] > 0


def test_pea_goes_to_200_m_at_most():
    depths = np.array([0.0, 50.0, 100.0, 199.0, 250.0])
    temperature = np.array([14.0, 12.0, 11.0, 10.0, 9.0])
    deep = st.profile_measures(depths, temperature, None, 1.0, 495.0, 500.0, -12.0, 48.0)
    shallow = st.profile_measures(depths[:4], temperature[:4], None, 1.0, 199.0, 200.0, -12.0, 48.0)
    assert deep["pea_t"] == pytest.approx(shallow["pea_t"], rel=0.02)
    # a cast reaching 250 m of a 500 m column is far short of the bottom
    assert np.isnan(deep["dt"])


def test_measures_are_one_row_per_cast_and_measure():
    salinity = np.full(4, 35.0)
    a = _cast(np.array([0.0, 20.0, 40.0, 59.0]), np.array([15.0, 14.0, 10.0, 10.0]), salinity)
    b = _cast(np.array([0.0, 20.0, 40.0, 59.0]), np.array([12.0, 12.0, 12.0, 12.0]), salinity).assign(day=16)
    casts = pd.concat([_info(1.0, 59.0, 60.0, 15.0, 10.0, 35.0, 35.0), _info(1.0, 59.0, 60.0, 12.0, 12.0, 35.0, 35.0).assign(day=16)])
    table = st.measures(pd.concat([a, b]), casts)
    assert sorted(set(table.day)) == [15, 16]
    assert set(table.measure) == {"dt", "pea_t", "pea", "mld"}
    assert list(table.columns[:5]) == ["lon", "lat", "year", "month", "day"]


def test_agreement_counts_stratified_and_mixed_casts():
    frame = pd.DataFrame({
        "measure": ["dt", "dt", "dt", "dt", "mld"],
        "observation": [2.0, 2.0, 0.1, 0.1, 20.0],
        "model": [3.0, 0.2, 1.0, 0.0, 30.0],
    })
    table = st.agreement(frame)
    row = table.query("measure == 'dt'").iloc[0]
    assert (row["both stratified"], row["observed only"], row["modelled only"], row["both mixed"]) == (1, 1, 1, 1)
    assert row["agreement"] == pytest.approx(0.5)
    assert "mld" not in set(table.measure)
