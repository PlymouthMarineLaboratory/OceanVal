"""Thinning profiles (oceanval.thinning): which are kept in each cell and
month, by how much of the water column they cover, and which of their levels.
Made-up profiles, as arrays: no files."""

import numpy as np
import pytest

from oceanval import thinning


def _profiles(rows):
    """Arrays for thinning.choose from rows, dicts of lon, lat, month, day,
    when, the depths sampled (depths) and those with salinity too (salty,
    all of them unless given)."""
    n_levels = max(len(x["depths"]) for x in rows)
    depth = np.full((len(rows), n_levels), np.nan)
    good = np.zeros((len(rows), n_levels), dtype=bool)
    salty = np.zeros((len(rows), n_levels), dtype=bool)
    for i, row in enumerate(rows):
        n = len(row["depths"])
        depth[i, :n] = row["depths"]
        good[i, :n] = True
        salty[i, :n] = np.isin(row["depths"], row.get("salty", row["depths"]))
    column = lambda name, default: np.array([x.get(name, default) for x in rows])
    return dict(
        lon=column("lon", 0.5), lat=column("lat", 50.5), month=column("month", 1), day=column("day", 1),
        when=column("when", 0), temperature=thinning.spans(depth, good), both=thinning.spans(depth, salty),
    )


def _choose(rows, options=None, water=100.0, **more):
    found = _profiles(rows)
    water_depth = None if water is None else np.broadcast_to(np.asarray(water, dtype=float), (len(rows),))
    return thinning.choose(thinning.check(options), water_depth=water_depth, **found, **more)


FULL = [2.0, 30.0, 60.0, 95.0]


class TestCheck:
    def test_none_and_true_are_the_defaults(self):
        assert thinning.check(None) == thinning.DEFAULTS
        assert thinning.check(True) == thinning.DEFAULTS
        assert thinning.is_default(thinning.check({}))

    def test_false_is_no_thinning(self):
        assert thinning.check(False) is None

    def test_some_options_keep_the_other_defaults(self):
        found = thinning.check({"cell": 2, "max_profiles": None})
        assert found == {"cell": 2.0, "max_profiles": None, "coverage": 0.8, "levels": True}
        assert not thinning.is_default(found)

    @pytest.mark.parametrize(
        "value",
        [
            "yes", 5, {"cells": 1}, {"cell": 0}, {"cell": -1}, {"cell": 90}, {"cell": "1"}, {"cell": True},
            {"max_profiles": 0}, {"max_profiles": 2.5}, {"max_profiles": True},
            {"coverage": 1.5}, {"coverage": -0.1}, {"coverage": "most"}, {"levels": "standard"}, {"levels": 1},
        ],
    )
    def test_what_is_not_an_option_is_refused(self, value):
        with pytest.raises(ValueError):
            thinning.check(value)

    def test_keys_tell_the_options_apart(self):
        options = [None, {}, {"cell": 2}, {"max_profiles": 1}, {"max_profiles": None}, {"coverage": 0.5}, {"levels": False}]
        keys = [thinning.key(thinning.check(False if x is None else x)) for x in options]
        assert len(set(keys)) == len(keys)
        assert thinning.key(None) == "off"

    def test_it_is_described(self):
        text = thinning.describe(thinning.check(None))
        assert "at most 5 profiles in each 1° cell in each month" in text
        assert "80% of the water column" in text and "2000 m" in text and "standard depths" in text
        assert "water column" not in thinning.describe(thinning.check(None), surface=True)
        assert thinning.describe(thinning.check({"max_profiles": 1})).startswith("at most 1 profile in")
        assert thinning.describe(None) == "every profile and level is used"

    def test_a_report_page_says_it_from_the_record_of_the_matchup(self):
        record = {"thinning": thinning.check(None), "salinity_needed": False}
        text = thinning.report_text(record, "EN4")
        assert text == f"The EN4 profiles compared are a subset of those available: {thinning.describe(record['thinning'])}."
        assert "water column" not in thinning.report_text(record, "EN4", surface=True)
        # profiles without salinity left out (stratification's, by a density definition)
        assert thinning.report_text(dict(record, salinity_needed=True), "EN4").endswith(" Profiles without salinity were left out.")
        # not thinned, or a matchup made before there was thinning, or no record: nothing
        for none in ({"thinning": None, "salinity_needed": False}, {"start": 2000}, None):
            assert thinning.report_text(none, "EN4") is None


class TestTheMostInACellAndMonth:
    def test_no_more_than_the_most_are_kept(self):
        rows = [dict(depths=FULL, day=day, when=day) for day in range(1, 11)]
        keep, with_salinity = _choose(rows)
        assert keep.sum() == 5 and with_salinity.sum() == 5

    def test_each_cell_has_its_own(self):
        rows = [dict(depths=FULL, lon=lon, day=day, when=day) for lon in (0.5, 1.5) for day in range(1, 11)]
        keep, _ = _choose(rows)
        assert keep[:10].sum() == 5 and keep[10:].sum() == 5

    def test_each_month_has_its_own(self):
        rows = [dict(depths=FULL, month=month, day=day, when=day) for month in (1, 2) for day in range(1, 11)]
        keep, _ = _choose(rows)
        assert keep[:10].sum() == 5 and keep[10:].sum() == 5

    def test_a_smaller_cell_keeps_more(self):
        rows = [dict(depths=FULL, lon=0.1 + 0.25 * i, day=day, when=day) for i in range(4) for day in range(1, 4)]
        assert _choose(rows, {"max_profiles": 1})[0].sum() == 1
        assert _choose(rows, {"max_profiles": 1, "cell": 0.25})[0].sum() == 4

    def test_none_keeps_them_all(self):
        rows = [dict(depths=FULL, day=day, when=day) for day in range(1, 11)]
        assert _choose(rows, {"max_profiles": None})[0].all()

    def test_cells_do_not_straddle_zero(self):
        rows = [dict(depths=FULL, lon=-0.5), dict(depths=FULL, lon=0.5)]
        assert _choose(rows, {"max_profiles": 1})[0].all()


class TestTheOrder:
    def test_those_with_salinity_come_first(self):
        rows = [dict(depths=FULL, salty=[], day=day, when=day) for day in (1, 2, 3, 4)]
        rows += [dict(depths=FULL, day=day, when=day) for day in (5, 6, 7)]
        keep, with_salinity = _choose(rows)
        assert keep.sum() == 5
        assert keep[4:].all() and with_salinity[4:].all()
        assert keep[:4].sum() == 2 and not with_salinity[:4].any()

    def test_those_chosen_with_salinity_are_those_chosen_when_it_is_needed(self):
        # what a matchup that needs salinity is given is this choice, less those without
        rows = [dict(depths=FULL, salty=[] if i % 3 else FULL, day=1 + i % 7, when=i, lon=0.5 + i % 2) for i in range(40)]
        keep, with_salinity = _choose(rows, {"max_profiles": 3})
        salty_only = [x for x in rows if x["salty"]]
        keep_salty, _ = _choose(salty_only, {"max_profiles": 3})
        assert [x["when"] for x, kept in zip(rows, with_salinity) if kept] == [
            x["when"] for x, kept in zip(salty_only, keep_salty) if kept
        ]

    def test_salinity_that_does_not_cover_the_column_is_as_none(self):
        rows = [dict(depths=FULL, salty=[2.0, 30.0], day=1), dict(depths=FULL, day=2, when=2)]
        keep, with_salinity = _choose(rows, {"max_profiles": 1})
        assert keep.tolist() == [False, True] and with_salinity.tolist() == [False, True]

    def test_the_days_are_spread(self):
        # a mooring's six profiles of one day, and one profile on each of two others
        rows = [dict(depths=FULL, day=1, when=i) for i in range(6)]
        rows += [dict(depths=FULL, day=2, when=10), dict(depths=FULL, day=3, when=11)]
        keep, _ = _choose(rows, {"max_profiles": 3})
        assert keep.tolist() == [True, False, False, False, False, False, True, True]

    def test_the_deeper_of_a_day_is_first(self):
        rows = [dict(depths=[2.0, 30.0, 82.0], when=0), dict(depths=[2.0, 30.0, 99.0], when=1)]
        assert _choose(rows, {"max_profiles": 1})[0].tolist() == [False, True]

    def test_then_the_one_with_more_samples(self):
        rows = [dict(depths=[2.0, 50.0, 99.0], when=0), dict(depths=[2.0, 25.0, 50.0, 75.0, 99.0], when=1)]
        assert _choose(rows, {"max_profiles": 1})[0].tolist() == [False, True]

    def test_the_same_are_chosen_whatever_order_they_come_in(self):
        rng = np.random.default_rng(1)
        rows = [
            dict(depths=[2.0, 30.0, float(rng.integers(40, 100))], lon=float(rng.uniform(0, 3)), lat=float(rng.uniform(50, 52)),
                 day=int(rng.integers(1, 28)), when=i, salty=[] if i % 4 == 0 else None)
            for i in range(300)
        ]
        for row in rows:
            if row["salty"] is None:
                del row["salty"]
        keep, _ = _choose(rows, {"max_profiles": 2})
        chosen = {x["when"] for x, kept in zip(rows, keep) if kept}
        order = rng.permutation(len(rows))
        shuffled = [rows[i] for i in order]
        keep_shuffled, _ = _choose(shuffled, {"max_profiles": 2})
        assert {x["when"] for x, kept in zip(shuffled, keep_shuffled) if kept} == chosen
        assert 0 < len(chosen) < len(rows)


class TestCoveringTheWaterColumn:
    def test_the_share_is_of_the_water_depth(self):
        rows = [dict(depths=[2.0, 30.0, 70.0]), dict(depths=[2.0, 30.0, 85.0], lon=1.5)]
        assert _choose(rows, water=100.0)[0].tolist() == [False, True]

    def test_and_of_2000_m_where_the_sea_is_deeper(self):
        # an Argo float's 2000 m is all of it, in 4000 m of water
        rows = [dict(depths=[2.0, 500.0, 1500.0]), dict(depths=[2.0, 500.0, 1700.0], lon=1.5), dict(depths=[2.0, 500.0, 2000.0], lon=2.5)]
        assert _choose(rows, water=4000.0)[0].tolist() == [False, True, True]

    def test_the_share_asked_can_be_changed(self):
        rows = [dict(depths=[2.0, 30.0, 55.0])]
        assert not _choose(rows)[0].any()
        assert _choose(rows, {"coverage": 0.5})[0].all()

    def test_it_must_start_near_the_surface_with_three_samples(self):
        rows = [dict(depths=[15.0, 50.0, 95.0]), dict(depths=[2.0, 95.0], lon=1.5), dict(depths=[9.0, 50.0, 95.0], lon=2.5)]
        assert _choose(rows)[0].tolist() == [False, False, True]

    def test_any_share_takes_any_profile(self):
        rows = [dict(depths=[40.0]), dict(depths=[2.0, 95.0], lon=1.5)]
        assert _choose(rows, {"coverage": 0})[0].all()

    def test_where_the_model_has_no_sea_none_is_kept(self):
        rows = [dict(depths=FULL), dict(depths=FULL, lon=1.5), dict(depths=FULL, lon=2.5)]
        assert _choose(rows, water=[np.nan, 0.0, 100.0])[0].tolist() == [False, False, True]
        assert _choose(rows, {"coverage": 0}, water=[np.nan, 0.0, 100.0])[0].tolist() == [False, False, True]

    def test_without_a_water_depth_no_share_is_asked(self):
        rows = [dict(depths=[2.0, 30.0, 40.0]), dict(depths=[20.0, 30.0, 40.0], lon=1.5)]
        assert _choose(rows, water=None)[0].tolist() == [True, False]

    def test_a_surface_matchup_asks_only_for_a_sample_at_the_top(self):
        rows = [dict(depths=[4.0]), dict(depths=[6.0, 50.0, 95.0], lon=1.5)]
        assert _choose(rows, water=None, surface_only=True)[0].tolist() == [True, False]

    def test_nothing_kept_of_nothing(self):
        keep, with_salinity = _choose([dict(depths=[50.0])])
        assert not keep.any() and not with_salinity.any()


class TestStandardLevels:
    def test_a_fine_cast_is_left_with_the_sample_at_each_standard_depth(self):
        depth = np.arange(0.0, 201.0)[None, :]
        keep = thinning.standard_levels(depth, np.ones(depth.shape, dtype=bool))
        assert depth[keep].tolist() == list(range(0, 100, 5)) + [100, 125, 150, 175, 200]

    def test_the_nearest_sample_is_kept_as_it_was_measured(self):
        depth = np.array([[1.3, 3.6, 6.2, 8.8, 11.1, 48.0, 51.5, 300.0]])
        keep = thinning.standard_levels(depth, np.ones(depth.shape, dtype=bool))
        # 0 m: 1.3; 5 m: 6.2, nearer than 3.6; 10 m: 11.1, nearer than 8.8; 50 m: 51.5, nearer than 48; 300 m
        assert depth[keep].tolist() == [1.3, 6.2, 11.1, 51.5, 300.0]

    def test_a_coarse_cast_keeps_every_sample(self):
        depth = np.array([[1.0, 20.0, 60.0, 110.0, np.nan]])
        good = np.isfinite(depth)
        assert thinning.standard_levels(depth, good)[good].all()

    def test_the_shallowest_and_the_deepest_are_always_kept(self):
        depth = np.array([[3.0, 4.0, 5.0, 96.0, 97.0, 98.0]])
        keep = thinning.standard_levels(depth, np.ones(depth.shape, dtype=bool))
        assert depth[keep].tolist() == [3.0, 5.0, 96.0, 98.0]

    def test_only_samples_are_kept(self):
        depth = np.array([[0.0, 5.0, 10.0, 15.0]])
        good = np.array([[True, False, True, False]])
        assert thinning.standard_levels(depth, good).tolist() == [[True, False, True, False]]

    def test_a_sample_with_salinity_is_taken_before_a_nearer_one_without(self):
        depth = np.array([[2.0, 49.0, 52.0, 99.0]])
        good = np.ones(depth.shape, dtype=bool)
        salty = np.array([[True, False, True, True]])
        assert depth[thinning.standard_levels(depth, good, salty)].tolist() == [2.0, 52.0, 99.0]

    def test_the_ends_of_the_salinity_are_kept_too(self):
        depth = np.array([[1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0]])
        good = np.ones(depth.shape, dtype=bool)
        salty = np.array([[False, True, True, True, True, True, False]])
        kept = depth[thinning.standard_levels(depth, good, salty)].tolist()
        assert {1.0, 2.0, 6.0, 7.0} <= set(kept)

    def test_each_profile_is_thinned_on_its_own(self):
        depth = np.vstack([np.arange(0.0, 50.0), np.arange(100.0, 150.0)])
        keep = thinning.standard_levels(depth, np.ones(depth.shape, dtype=bool))
        assert depth[0][keep[0]].tolist() == [0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 49]
        assert depth[1][keep[1]].tolist() == [100, 125, 149]

    def test_nothing_of_nothing(self):
        assert not thinning.standard_levels(np.full((2, 3), np.nan), np.zeros((2, 3), dtype=bool)).any()
