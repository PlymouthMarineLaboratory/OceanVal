"""EN4 profiles (oceanval.en4): its quality control, box and dates read from a
small file laid out as EN4's are, its addresses, and the sizes the window
gives. No network."""

import zipfile

import netCDF4
import numpy as np
import pytest

from oceanval import en4


def _write_month(path, profiles):
    """A monthly profile file laid out as EN4's, with profiles a list of dicts
    of lon, lat, days (since 1950), depth, temperature, salinity (lists over
    the levels) and the QC characters (position, potm, psal, deph, the level
    potm_levels/psal_levels strings) and the flags."""
    n_levels = max(len(x["depth"]) for x in profiles)
    with netCDF4.Dataset(path, "w") as f:
        f.createDimension("N_PROF", len(profiles))
        f.createDimension("N_LEVELS", n_levels)
        for name, dtype, dims in [
            ("LONGITUDE", "f8", ("N_PROF",)), ("LATITUDE", "f8", ("N_PROF",)), ("JULD", "f8", ("N_PROF",)),
            ("QC_FLAGS_PROFILES", "i4", ("N_PROF",)),
        ]:
            f.createVariable(name, dtype, dims)
        for name in ["POSITION_QC", "PROFILE_POTM_QC", "PROFILE_PSAL_QC", "PROFILE_DEPH_QC"]:
            f.createVariable(name, "S1", ("N_PROF",))
        for name in ["DEPH_CORRECTED", "POTM_CORRECTED", "PSAL_CORRECTED"]:
            f.createVariable(name, "f4", ("N_PROF", "N_LEVELS"), fill_value=99999.0)
        for name in ["DEPH_CORRECTED_QC", "POTM_CORRECTED_QC", "PSAL_CORRECTED_QC"]:
            f.createVariable(name, "S1", ("N_PROF", "N_LEVELS"))
        f["JULD"].units = "days since 1950-01-01 00:00:00 utc"
        for i, p in enumerate(profiles):
            f["LONGITUDE"][i] = p["lon"]
            f["LATITUDE"][i] = p["lat"]
            f["JULD"][i] = p["days"]
            f["QC_FLAGS_PROFILES"][i] = p.get("flags", 0)
            f["POSITION_QC"][i] = p.get("position", "1")
            f["PROFILE_POTM_QC"][i] = p.get("potm", "1")
            f["PROFILE_PSAL_QC"][i] = p.get("psal", "1")
            f["PROFILE_DEPH_QC"][i] = p.get("deph", "1")
            n = len(p["depth"])
            f["DEPH_CORRECTED"][i, :n] = p["depth"]
            f["POTM_CORRECTED"][i, :n] = p["temperature"]
            f["PSAL_CORRECTED"][i, :n] = p["salinity"]
            levels = lambda key: np.array(list(p.get(key, "1" * n).ljust(n_levels, "0")), dtype="S1")
            f["DEPH_CORRECTED_QC"][i, :] = levels("deph_levels")
            f["POTM_CORRECTED_QC"][i, :] = levels("potm_levels")
            f["PSAL_CORRECTED_QC"][i, :] = levels("psal_levels")


def _profile(lon=-5.0, lat=50.0, days=22841.5, **extra):
    # 22841.5 days after 1950-01-01 is 2012-07-15 12:00
    p = {"lon": lon, "lat": lat, "days": days, "depth": [1.0, 20.0, 60.0],
         "temperature": [15.0, 12.0, 10.0], "salinity": [35.0, 35.1, 35.2]}
    p.update(extra)
    return p


def test_accepted_levels_are_read_with_their_date(tmp_path):
    path = tmp_path / "month.nc"
    _write_month(path, [_profile()])
    df = en4.read_month(str(path))
    assert list(df.columns) == en4.COLUMNS
    assert len(df) == 3
    assert (df.year.unique().tolist(), df.month.unique().tolist(), df.day.unique().tolist()) == ([2012], [7], [15])
    assert df.depth.tolist() == [1.0, 20.0, 60.0]
    assert df.observation.tolist() == pytest.approx([15.0, 12.0, 10.0])
    assert df.salinity.tolist() == pytest.approx([35.0, 35.1, 35.2])


def test_rejected_profiles_and_duplicates_are_left_out(tmp_path):
    path = tmp_path / "month.nc"
    _write_month(path, [
        _profile(lon=-1.0, position="4"),
        _profile(lon=-2.0, potm="4"),
        _profile(lon=-3.0, flags=en4.DUPLICATE_BIT),
        _profile(lon=-4.0, deph="4"),
        _profile(lon=-6.0),
    ])
    df = en4.read_month(str(path))
    assert df.lon.unique().tolist() == [-6.0]


def test_rejected_levels_and_salinity(tmp_path):
    path = tmp_path / "month.nc"
    _write_month(path, [
        # the second level's temperature is rejected, and the third's depth
        _profile(lon=-5.0, potm_levels="141", deph_levels="114"),
        # the salinity profile is rejected: its levels stay, without salinity
        _profile(lon=-6.0, psal="4"),
        # one salinity level is rejected
        _profile(lon=-7.0, psal_levels="411"),
    ])
    df = en4.read_month(str(path))
    assert df.query("lon == -5").depth.tolist() == [1.0]
    assert df.query("lon == -6").salinity.isna().all() and len(df.query("lon == -6")) == 3
    assert np.isnan(df.query("lon == -7").salinity.iloc[0])
    assert df.query("lon == -7").salinity.iloc[1:].tolist() == pytest.approx([35.1, 35.2])


def test_box_and_longitudes_over_180(tmp_path):
    path = tmp_path / "month.nc"
    _write_month(path, [_profile(lon=355.0), _profile(lon=30.0), _profile(lat=70.0)])
    df = en4.read_month(str(path), lon_lim=(-20, 13), lat_lim=(40, 65))
    assert df.lon.unique().tolist() == [-5.0]


def test_a_year_is_read_from_its_zip(tmp_path):
    for month in (7, 8):
        _write_month(tmp_path / f"EN.4.2.2.f.profiles.g10.2012{month:02d}.nc", [_profile(days=22841.5 + 31 * (month - 7))])
    zipped = tmp_path / "en4_2012.zip"
    with zipfile.ZipFile(zipped, "w") as archive:
        for month in (7, 8):
            name = f"EN.4.2.2.f.profiles.g10.2012{month:02d}.nc"
            archive.write(tmp_path / name, name)
    told = []
    df = en4.read_zip(str(zipped), on_month=lambda done, total: told.append((done, total)))
    assert sorted(df.month.unique().tolist()) == [7, 8]
    assert told == [(1, 2), (2, 2)]


def test_addresses_before_and_after_2021():
    assert en4.url(2012) == "https://www.metoffice.gov.uk/hadobs/en4/data/en4-2-1/EN.4.2.2/EN.4.2.2.profiles.g10.2012.zip"
    assert en4.url(2021) == "https://www.metoffice.gov.uk/hadobs/en4/data/en4-2-1/EN.4.2.2.profiles.g10.2021.zip"


def test_sizes_for_the_window():
    assert en4.total_gb(2012, 2014) == pytest.approx((528 + 692 + 780) / 1000)
    assert en4.total_gb(2014, 2012) == 0.0
    # a year after the last measured is taken to be as big as it
    assert en4.year_mb(2030) == en4.MB_PER_YEAR[max(en4.MB_PER_YEAR)]
    assert en4.sizes()["2012"] == 528


# thinning (oceanval.thinning) as the profiles are read

DEEP = {"depth": [float(x) for x in range(1, 100)], "temperature": [10.0] * 99, "salinity": [35.0] * 99}


def _days(day):
    """Days since 1950 of noon on a day of July 2012."""
    return 22841.5 + (day - 15)


def _zip_of(tmp_path, profiles, year=2012):
    """A year's zip of one month, of profiles."""
    name = f"EN.4.2.2.f.profiles.g10.{year}07.nc"
    _write_month(tmp_path / name, profiles)
    zipped = tmp_path / f"en4_{year}.zip"
    with zipfile.ZipFile(zipped, "w") as archive:
        archive.write(tmp_path / name, name)
    return zipped


@pytest.fixture
def fetched(tmp_path, monkeypatch):
    """EN4's downloads taken from a zip made here: the list of the years fetched, and a function making the zip."""
    import shutil

    en4.clear_kept()
    years, zips = [], {}

    def fetch(year, path):
        years.append(year)
        shutil.copy(zips[year], path)

    def make(profiles, year=2012):
        zips[year] = _zip_of(tmp_path, profiles, year)

    monkeypatch.setattr(en4, "fetch", fetch)
    yield years, make
    en4.clear_kept()


def test_no_thinning_is_every_level(tmp_path):
    path = tmp_path / "month.nc"
    _write_month(path, [_profile(**DEEP), _profile(lon=-6.0)])
    assert len(en4.read_month(str(path))) == 99 + 3
    assert en4.read_month(str(path), thin=None).equals(en4.read_month(str(path)))


def test_the_most_profiles_of_a_cell_are_kept(tmp_path):
    path = tmp_path / "month.nc"
    _write_month(path, [_profile(lon=-5.5 + 0.01 * day, days=_days(day)) for day in range(1, 9)])
    thin = en4.thinning_mod.check({"max_profiles": 2, "coverage": 0})
    df = en4.read_month(str(path), thin=thin)
    assert list(df.columns) == en4.COLUMNS
    assert df.drop_duplicates(["lon", "lat", "day"]).shape[0] == 2
    # each of its three levels is kept, as they are far apart
    assert len(df) == 6


def test_levels_are_thinned_to_standard_depths(tmp_path):
    path = tmp_path / "month.nc"
    _write_month(path, [_profile(**DEEP)])
    df = en4.read_month(str(path), thin=en4.thinning_mod.check({"coverage": 0}))
    assert df.depth.tolist() == [1.0] + [float(x) for x in range(5, 100, 5)] + [99.0]
    every = en4.read_month(str(path), thin=en4.thinning_mod.check({"coverage": 0, "levels": False}))
    assert len(every) == 99


def test_profiles_are_chosen_by_the_models_water_depth(tmp_path):
    path = tmp_path / "month.nc"
    _write_month(path, [
        # 60 m of 70 m of water; 60 m of 200 m; and where the model has no sea
        _profile(lon=-5.0), _profile(lon=-6.0), _profile(lon=-7.0),
    ])
    asked = []

    def water_depth(lon, lat):
        asked.append((list(lon), list(lat)))
        return np.where(lon == -5.0, 70.0, np.where(lon == -6.0, 200.0, np.nan))

    df = en4.read_month(str(path), thin=en4.thinning_mod.check(None), water_depth=water_depth)
    assert df.lon.unique().tolist() == [-5.0]
    assert asked == [([-5.0, -6.0, -7.0], [50.0, 50.0, 50.0])]


def test_the_water_depth_of_a_year_is_asked_once(tmp_path):
    # each time it is asked the model's grid is searched, so it is asked once, of every place of the year
    months = {
        "07": [_profile(lon=-5.0), _profile(lon=-6.0), _profile(lon=-6.0, days=_days(16))],
        "08": [_profile(lon=-5.0, days=_days(46)), _profile(lon=-7.0, days=_days(46))],
    }
    zipped = tmp_path / "en4_2012.zip"
    with zipfile.ZipFile(zipped, "w") as archive:
        for month, profiles in months.items():
            name = f"EN.4.2.2.f.profiles.g10.2012{month}.nc"
            _write_month(tmp_path / name, profiles)
            archive.write(tmp_path / name, name)
    asked = []

    def water_depth(lon, lat):
        asked.append(sorted(zip(lon.tolist(), lat.tolist())))
        return np.where(lon == -5.0, 70.0, np.where(lon == -6.0, 200.0, np.nan))

    thin = en4.thinning_mod.check(None)
    [(frame, kept, read)] = en4.read_zip(str(zipped), uses=[(thin, False)], water_depth=water_depth)
    assert asked == [[(-7.0, 50.0), (-6.0, 50.0), (-5.0, 50.0)]]
    # 60 m of 70 m of water, in each month; 60 m of 200 m and where the model has no sea are left out
    assert frame.lon.unique().tolist() == [-5.0] and sorted(frame.month.unique().tolist()) == [7, 8]
    assert (kept, read) == (2, 5)

    # a model whose water depth cannot be worked out: no share of it is asked
    [(frame, kept, read)] = en4.read_zip(str(zipped), uses=[(thin, False)], water_depth=lambda lon, lat: None)
    assert (kept, read) == (5, 5)

    # and a surface matchup does not ask for it
    en4.read_zip(str(zipped), uses=[(thin, True)], water_depth=water_depth)
    assert len(asked) == 1


def test_a_surface_matchup_is_given_only_the_top(tmp_path):
    path = tmp_path / "month.nc"
    _write_month(path, [_profile(**DEEP), _profile(lon=-6.0, depth=[8.0, 20.0, 60.0])])
    df = en4.read_month(str(path), thin=en4.thinning_mod.check({"levels": False}), surface_only=True)
    assert df.lon.unique().tolist() == [-5.0]
    assert df.depth.tolist() == [1.0, 2.0, 3.0, 4.0, 5.0]


def test_a_year_is_fetched_once_for_all_that_a_run_expects(fetched):
    years, make = fetched
    make([_profile(**DEEP), _profile(lon=-6.0, psal="4", **DEEP)])
    thin = en4.thinning_mod.check(None)
    en4.expect([(thin, False), (thin, True), (thin, False)])
    water = lambda lon, lat: np.full(len(lon), 100.0)
    box = ([-20, 13], [40, 65])
    strat = en4.download_point_data({"kind": "en4", "variable": "stratification"}, 2012, 2012, *box, thinning=thin, water_depth=water, layer="all")
    assert list(strat.columns) == en4.COLUMNS and sorted(strat.lon.unique().tolist()) == [-6.0, -5.0]
    surface = en4.download_point_data({"kind": "en4", "variable": "temperature"}, 2012, 2012, *box, thinning=thin, layer="surface")
    assert list(surface.columns) == en4.POINT_COLUMNS and surface.depth.max() <= 5
    salinity = en4.download_point_data({"kind": "en4", "variable": "salinity"}, 2012, 2012, *box, thinning=thin, water_depth=water, layer="all")
    assert salinity.lon.unique().tolist() == [-5.0]
    assert years == [2012]
    # and its zip is not kept once everything expected has been read from it
    assert en4._zips == {}


def test_a_year_is_fetched_once_when_the_surface_is_asked_for_first(fetched):
    years, make = fetched
    make([_profile(**DEEP)])
    thin = en4.thinning_mod.check(None)
    en4.expect([(thin, False), (thin, True)])
    box = ([-20, 13], [40, 65])
    en4.download_point_data({"kind": "en4", "variable": "temperature"}, 2012, 2012, *box, thinning=thin, layer="surface")
    # the water column needs the model's water depth, which the surface did not have: the zip is kept for it
    assert list(en4._zips) == [2012]
    column = en4.download_point_data(
        {"kind": "en4", "variable": "temperature"}, 2012, 2012, *box, thinning=thin, layer="all",
        water_depth=lambda lon, lat: np.full(len(lon), 100.0),
    )
    assert len(column) == 21 and years == [2012] and en4._zips == {}


def test_stratification_that_needs_salinity_is_given_only_profiles_with_it(fetched):
    years, make = fetched
    make([_profile(**DEEP), _profile(lon=-6.0, psal="4", **DEEP)])
    thin = en4.thinning_mod.check(None)
    water = lambda lon, lat: np.full(len(lon), 100.0)
    arguments = ({"kind": "en4", "variable": "stratification"}, 2012, 2012, [-20, 13], [40, 65])
    needed = en4.download_point_data(*arguments, thinning=thin, water_depth=water, layer="all", salinity_needed=True)
    assert needed.lon.unique().tolist() == [-5.0]
    either = en4.download_point_data(*arguments, thinning=thin, water_depth=water, layer="all")
    assert sorted(either.lon.unique().tolist()) == [-6.0, -5.0]
    # and unthinned profiles are all kept, as before
    every = en4.download_point_data(*arguments, salinity_needed=True)
    assert sorted(every.lon.unique().tolist()) == [-6.0, -5.0] and len(every) == 2 * 99
    assert years == [2012, 2012]


def test_a_new_run_forgets_what_was_chosen_by_another_models_depth(fetched):
    years, make = fetched
    make([_profile(**DEEP)])
    thin = en4.thinning_mod.check(None)
    arguments = ({"kind": "en4", "variable": "temperature"}, 2012, 2012, [-20, 13], [40, 65])
    shallow = en4.download_point_data(*arguments, thinning=thin, layer="all", water_depth=lambda lon, lat: np.full(len(lon), 100.0))
    assert len(shallow) > 0
    en4.expect([(thin, False)])
    deep = en4.download_point_data(*arguments, thinning=thin, layer="all", water_depth=lambda lon, lat: np.full(len(lon), 1000.0))
    assert len(deep) == 0 and years == [2012, 2012]
